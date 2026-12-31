package com.wincontroller.ets2

import android.Manifest
import android.annotation.SuppressLint
import android.app.AlertDialog
import android.bluetooth.BluetoothAdapter
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothManager
import android.bluetooth.BluetoothSocket
import android.content.pm.PackageManager
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.view.MotionEvent
import android.view.View
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.appcompat.app.AppCompatActivity
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat
import org.json.JSONObject
import java.io.OutputStream
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress
import java.net.Socket
import java.util.UUID
import java.util.concurrent.Executors
import kotlin.math.abs

class MainActivity : AppCompatActivity(), SensorEventListener {

    private val executor = Executors.newSingleThreadExecutor()
    private val uiHandler = Handler(Looper.getMainLooper())
    private val sppUuid: UUID = UUID.fromString("00001101-0000-1000-8000-00805F9B34FB")

    private var connMode = "wifi" // "wifi", "bt", "usb"
    private var usbSocket: Socket? = null
    private var usbOut: OutputStream? = null
    private var tiltEnabled = false
    private var pcIp = "192.168.1.15"
    private var pcPin = ""

    private var udpSocket: DatagramSocket? = null
    private var btSocket: BluetoothSocket? = null
    private var btOut: OutputStream? = null

    private lateinit var sensorManager: SensorManager
    private lateinit var steeringWheel: SteeringWheelView
    private lateinit var dashCluster: DashboardClusterView
    private lateinit var gasPedal: PedalView
    private lateinit var brakePedal: PedalView
    private lateinit var tvStatus: TextView
    private lateinit var btnTilt: Button

    private var lastTiltSent = 0f
    private var currentGas = 0f
    private var currentBrake = 0f
    private var gearIndex = 0 // -1 = R, 0 = N, 1..12 = Gears
    private var tickCount = 0

    private val dashTicker = object : Runnable {
        override fun run() {
            tickCount++
            if (dashCluster.engineOn && !dashCluster.parkingBrake) {
                if (currentGas > 0.05f) {
                    dashCluster.speedKmh = (dashCluster.speedKmh + currentGas * 1.4f).coerceAtMost(110f)
                    dashCluster.rpmRatio = (0.20f + currentGas * 0.72f).coerceIn(0.15f, 0.95f)
                } else if (currentBrake > 0.05f) {
                    dashCluster.speedKmh = (dashCluster.speedKmh - currentBrake * 3.0f).coerceAtLeast(0f)
                    dashCluster.rpmRatio = 0.14f
                } else {
                    dashCluster.speedKmh = (dashCluster.speedKmh - 0.35f).coerceAtLeast(0f)
                    dashCluster.rpmRatio = (0.14f + (dashCluster.speedKmh / 200f)).coerceAtMost(0.45f)
                }
            } else {
                dashCluster.speedKmh = (dashCluster.speedKmh - 2.0f).coerceAtLeast(0f)
                dashCluster.rpmRatio = if (dashCluster.engineOn) 0.14f else 0f
            }
            if (tickCount % 6 == 0) {
                dashCluster.blinkPhase = !dashCluster.blinkPhase
            }
            dashCluster.invalidate()
            uiHandler.postDelayed(this, 60L)
        }
    }

    @SuppressLint("ClickableViewAccessibility")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)

        tvStatus = findViewById(R.id.tvStatus)
        btnTilt = findViewById(R.id.btnTilt)
        steeringWheel = findViewById(R.id.steeringWheel)
        dashCluster = findViewById(R.id.dashCluster)
        gasPedal = findViewById(R.id.gasPedal)
        brakePedal = findViewById(R.id.brakePedal)
        sensorManager = getSystemService(SENSOR_SERVICE) as SensorManager

        gasPedal.isGas = true
        gasPedal.label = "GAS"
        brakePedal.isGas = false
        brakePedal.label = "BRAKE"

        val prefs = getSharedPreferences("ets2_pad", MODE_PRIVATE)
        pcIp = prefs.getString("ip", "192.168.1.15") ?: "192.168.1.15"
        pcPin = prefs.getString("pin", "") ?: ""
        udpSocket = DatagramSocket()

        findViewById<Button>(R.id.btnSetup).setOnClickListener { showConnectDialog() }
        btnTilt.setOnClickListener {
            tiltEnabled = !tiltEnabled
            btnTilt.text = if (tiltEnabled) "Tilt: ON" else "Tilt: OFF"
            if (!tiltEnabled) {
                steeringWheel.setExternalSteer(0f)
                sendPacket(JSONObject().put("cmd", "steer").put("value", 0.0))
            }
        }

        // Steering wheel rotation + center horn hub
        steeringWheel.onSteer = { value ->
            sendPacket(JSONObject().put("cmd", "steer").put("value", value.toDouble()))
        }
        steeringWheel.onHorn = { down ->
            sendPacket(JSONObject().put("cmd", "btn").put("name", "horn").put("down", down))
        }

        // Proportional Gas & Brake pedals
        gasPedal.onPedal = { value ->
            currentGas = value
            if (gearIndex == 0 && value > 0.1f) {
                gearIndex = 1
                updateGearLabel()
            }
            sendPacket(JSONObject().put("cmd", "pedal").put("which", "gas").put("value", value.toDouble()))
        }
        brakePedal.onPedal = { value ->
            currentBrake = value
            sendPacket(JSONObject().put("cmd", "pedal").put("which", "brake").put("value", value.toDouble()))
        }

        // Hold cab controls
        bindHold(R.id.btnAirHorn, "airhorn")
        bindHold(R.id.btnRetarder, "eng_brake")

        // Tap cab switches (also animate dashboard LEDs)
        bindTap(R.id.btnEngine, "engine") { dashCluster.engineOn = !dashCluster.engineOn }
        bindTap(R.id.btnHandbrake, "handbrake") { dashCluster.parkingBrake = !dashCluster.parkingBrake }
        bindTap(R.id.btnCruise, "cruise") { dashCluster.cruiseOn = !dashCluster.cruiseOn }
        bindTap(R.id.btnLights, "lights") { dashCluster.lightsOn = !dashCluster.lightsOn }
        bindTap(R.id.btnHiBeam, "highbeam") { dashCluster.highBeamOn = !dashCluster.highBeamOn }
        bindTap(R.id.btnWipers, "wipers")
        bindTap(R.id.btnTrailer, "trailer")
        bindTap(R.id.btnCam1, "cam_cabin")
        bindTap(R.id.btnCam2, "cam_chase")
        bindTap(R.id.btnMap, "map")
        bindTap(R.id.btnPause, "pause")

        bindTap(R.id.btnBlinkL, "blinker_left") {
            dashCluster.leftBlinker = !dashCluster.leftBlinker
            if (dashCluster.leftBlinker) dashCluster.rightBlinker = false
        }
        bindTap(R.id.btnBlinkR, "blinker_right") {
            dashCluster.rightBlinker = !dashCluster.rightBlinker
            if (dashCluster.rightBlinker) dashCluster.leftBlinker = false
        }
        bindTap(R.id.btnHazard, "hazards") {
            val both = !(dashCluster.leftBlinker && dashCluster.rightBlinker)
            dashCluster.leftBlinker = both
            dashCluster.rightBlinker = both
        }
        bindTap(R.id.btnGearUp, "shift_up") {
            gearIndex = (gearIndex + 1).coerceAtMost(12)
            updateGearLabel()
        }
        bindTap(R.id.btnGearDown, "shift_down") {
            gearIndex = (gearIndex - 1).coerceAtLeast(-1)
            updateGearLabel()
        }
    }

    private fun updateGearLabel() {
        dashCluster.gearText = when {
            gearIndex < 0 -> "R"
            gearIndex == 0 -> "N"
            else -> gearIndex.toString()
        }
    }

    override fun onResume() {
        super.onResume()
        uiHandler.post(dashTicker)
        val accel = sensorManager.getDefaultSensor(Sensor.TYPE_ACCELEROMETER)
        if (accel != null) {
            sensorManager.registerListener(this, accel, SensorManager.SENSOR_DELAY_GAME)
        }
    }

    override fun onPause() {
        super.onPause()
        uiHandler.removeCallbacks(dashTicker)
        sensorManager.unregisterListener(this)
    }

    override fun onSensorChanged(event: SensorEvent) {
        if (!tiltEnabled || steeringWheel.isTouched) return
        val norm = (event.values[1] / 5.5f).coerceIn(-1f, 1f)
        if (abs(norm - lastTiltSent) > 0.04f) {
            lastTiltSent = norm
            steeringWheel.setExternalSteer(norm)
            sendPacket(JSONObject().put("cmd", "steer").put("value", norm.toDouble()))
        }
    }

    override fun onAccuracyChanged(sensor: Sensor?, accuracy: Int) {}

    private fun bindTap(id: Int, name: String, onLocal: (() -> Unit)? = null) {
        findViewById<View>(id).setOnClickListener {
            onLocal?.invoke()
            sendPacket(JSONObject().put("cmd", "tap").put("name", name))
        }
    }

    @SuppressLint("ClickableViewAccessibility")
    private fun bindHold(id: Int, name: String) {
        findViewById<View>(id).setOnTouchListener { v, event ->
            when (event.actionMasked) {
                MotionEvent.ACTION_DOWN -> {
                    v.isPressed = true
                    sendPacket(JSONObject().put("cmd", "btn").put("name", name).put("down", true))
                }
                MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                    v.isPressed = false
                    sendPacket(JSONObject().put("cmd", "btn").put("name", name).put("down", false))
                }
            }
            true
        }
    }

    private fun showConnectDialog() {
        val options = arrayOf("USB Cable (Zero-Lag via ADB)", "Wi-Fi Low-Latency (UDP)", "Bluetooth (Paired Windows PC)")
        AlertDialog.Builder(this)
            .setTitle("ETS2 Connection Mode")
            .setItems(options) { _, which ->
                when (which) {
                    0 -> connectUsb()
                    1 -> showWifiDialog()
                    else -> pickBluetoothDevice()
                }
            }
            .show()
    }

    private fun showWifiDialog() {
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(40, 20, 40, 10)
        }
        val ipInput = EditText(this).apply { hint = "Windows PC IP"; setText(pcIp) }
        val pinInput = EditText(this).apply { hint = "4-digit PC PIN"; setText(pcPin) }
        box.addView(ipInput)
        box.addView(pinInput)

        AlertDialog.Builder(this)
            .setTitle("Wi-Fi UDP Settings")
            .setView(box)
            .setPositiveButton("Connect") { _, _ ->
                pcIp = ipInput.text.toString().trim()
                pcPin = pinInput.text.toString().trim()
                getSharedPreferences("ets2_pad", MODE_PRIVATE).edit()
                    .putString("ip", pcIp)
                    .putString("pin", pcPin)
                    .apply()
                connMode = "wifi"
                tvStatus.text = "Wi-Fi: $pcIp"
            }
            .setNegativeButton("Cancel", null)
            .show()
    }

    private fun hasBtPermission(): Boolean {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            return ContextCompat.checkSelfPermission(this, Manifest.permission.BLUETOOTH_CONNECT) ==
                PackageManager.PERMISSION_GRANTED
        }
        return true
    }

    @SuppressLint("MissingPermission")
    private fun pickBluetoothDevice() {
        if (!hasBtPermission()) {
            ActivityCompat.requestPermissions(
                this,
                arrayOf(Manifest.permission.BLUETOOTH_CONNECT, Manifest.permission.BLUETOOTH_SCAN),
                301
            )
            return
        }
        val manager = getSystemService(BLUETOOTH_SERVICE) as BluetoothManager
        val adapter: BluetoothAdapter? = manager.adapter
        if (adapter == null || !adapter.isEnabled) {
            Toast.makeText(this, "Turn ON Bluetooth first", Toast.LENGTH_SHORT).show()
            return
        }
        val paired = adapter.bondedDevices.toList()
        if (paired.isEmpty()) {
            Toast.makeText(this, "Pair your Windows PC in Bluetooth settings first", Toast.LENGTH_LONG).show()
            return
        }
        val labels = paired.map { "${it.name ?: "PC"} (${it.address})" }.toTypedArray()
        AlertDialog.Builder(this)
            .setTitle("Select Windows PC")
            .setItems(labels) { _, which -> connectBluetooth(paired[which]) }
            .show()
    }

    @SuppressLint("MissingPermission")
    private fun connectBluetooth(device: BluetoothDevice) {
        tvStatus.text = "BT Connecting..."
        executor.execute {
            try {
                btSocket?.close()
                val sock: BluetoothSocket = try {
                    val m = device.javaClass.getMethod("createRfcommSocket", Int::class.javaPrimitiveType)
                    m.invoke(device, 4) as BluetoothSocket
                } catch (_: Exception) {
                    device.createRfcommSocketToServiceRecord(sppUuid)
                }
                sock.connect()
                btSocket = sock
                btOut = sock.outputStream
                connMode = "bt"
                runOnUiThread { tvStatus.text = "BT Connected" }
            } catch (e: Exception) {
                runOnUiThread {
                    tvStatus.text = "BT Failed"
                    Toast.makeText(this, "Bluetooth failed: ${e.message}", Toast.LENGTH_LONG).show()
                }
            }
        }
    }


    private fun connectUsb() {
        tvStatus.text = "USB Connecting..."
        executor.execute {
            try {
                usbSocket?.close()
                val sock = Socket("127.0.0.1", 8767)
                sock.tcpNoDelay = true
                usbSocket = sock
                usbOut = sock.getOutputStream()
                connMode = "usb"
                runOnUiThread { tvStatus.text = "USB Connected" }
            } catch (e: Exception) {
                runOnUiThread {
                    tvStatus.text = "USB Failed"
                    Toast.makeText(
                        this,
                        "USB connect failed. Plug USB cable, enable USB Debugging, and click 'Enable USB Cable (ADB)' on PC.",
                        Toast.LENGTH_LONG
                    ).show()
                }
            }
        }
    }

    private fun sendPacket(payload: JSONObject) {
        payload.put("pin", pcPin)
        executor.execute {
            if (connMode == "usb") {
                try {
                    val out = usbOut ?: return@execute
                    out.write((payload.toString() + "\n").toByteArray(Charsets.UTF_8))
                    out.flush()
                } catch (_: Exception) {
                    runOnUiThread { tvStatus.text = "USB Lost" }
                }
            } else if (connMode == "bt") {
                try {
                    val out = btOut ?: return@execute
                    out.write((payload.toString() + "\n").toByteArray(Charsets.UTF_8))
                    out.flush()
                } catch (_: Exception) {
                    runOnUiThread { tvStatus.text = "BT Lost" }
                }
            } else {
                try {
                    val bytes = payload.toString().toByteArray(Charsets.UTF_8)
                    val pkt = DatagramPacket(bytes, bytes.size, InetAddress.getByName(pcIp), 8766)
                    udpSocket?.send(pkt)
                } catch (_: Exception) {
                }
            }
        }
    }

    override fun onDestroy() {
        super.onDestroy()
        uiHandler.removeCallbacks(dashTicker)
        try { usbSocket?.close() } catch (_: Exception) {}
        try { btSocket?.close() } catch (_: Exception) {}
        try { udpSocket?.close() } catch (_: Exception) {}
        executor.shutdownNow()
    }
}
