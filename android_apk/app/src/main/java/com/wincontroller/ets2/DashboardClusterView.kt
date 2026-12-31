package com.wincontroller.ets2

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.RectF
import android.util.AttributeSet
import android.view.View
import kotlin.math.cos
import kotlin.math.min
import kotlin.math.sin

class DashboardClusterView @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null
) : View(context, attrs) {

    var speedKmh = 0f
    var rpmRatio = 0.12f   // 0..1
    var gearText = "N"
    var engineOn = true
    var parkingBrake = false
    var lightsOn = false
    var highBeamOn = false
    var cruiseOn = false
    var leftBlinker = false
    var rightBlinker = false
    var blinkPhase = true

    private val bgPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#0C111B")
        style = Paint.Style.FILL
    }
    private val bezelPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#334155")
        style = Paint.Style.STROKE
        strokeWidth = 3f
    }
    private val arcPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeWidth = 5f
    }
    private val needlePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#F59E0B")
        strokeWidth = 4f
        strokeCap = Paint.Cap.ROUND
    }
    private val textPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#F8FAFC")
        textAlign = Paint.Align.CENTER
        isFakeBoldText = true
    }
    private val subPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#94A3B8")
        textAlign = Paint.Align.CENTER
    }
    private val rect = RectF()

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        val w = width.toFloat()
        val h = height.toFloat()
        rect.set(4f, 4f, w - 4f, h - 4f)
        canvas.drawRoundRect(rect, 18f, 18f, bgPaint)
        canvas.drawRoundRect(rect, 18f, 18f, bezelPaint)

        val dialR = min(h * 0.38f, w * 0.16f)
        val dialCy = h * 0.56f
        val leftCx = w * 0.22f
        val rightCx = w * 0.78f

        // Left Dial: RPM
        drawDial(canvas, leftCx, dialCy, dialR, if (engineOn) rpmRatio else 0f, "RPM", Color.parseColor("#38BDF8"))
        // Right Dial: Speed (0..120 km/h)
        drawDial(canvas, rightCx, dialCy, dialR, (speedKmh / 120f).coerceIn(0f, 1f), "${speedKmh.toInt()}", Color.parseColor("#F59E0B"))

        // Center Digital Truck Display (Gear + Telltale Indicators)
        val midX = w * 0.5f
        textPaint.textSize = (h * 0.28f).coerceIn(18f, 36f)
        textPaint.color = if (engineOn) Color.parseColor("#34D399") else Color.parseColor("#64748B")
        canvas.drawText(gearText, midX, h * 0.52f, textPaint)

        subPaint.textSize = (h * 0.12f).coerceIn(10f, 16f)
        canvas.drawText("GEAR", midX, h * 0.67f, subPaint)

        // Blinkers (top center)
        textPaint.textSize = (h * 0.18f).coerceIn(14f, 22f)
        textPaint.color = if (leftBlinker && blinkPhase) Color.parseColor("#22C55E") else Color.parseColor("#1E293B")
        canvas.drawText("◀", midX - w * 0.11f, h * 0.24f, textPaint)

        textPaint.color = if (rightBlinker && blinkPhase) Color.parseColor("#22C55E") else Color.parseColor("#1E293B")
        canvas.drawText("▶", midX + w * 0.11f, h * 0.24f, textPaint)

        // Bottom telltale LEDs: P | ENG | L | HI | CC
        val ledY = h * 0.87f
        subPaint.textSize = (h * 0.11f).coerceIn(9f, 14f)
        drawLed(canvas, midX - w * 0.14f, ledY, "P", parkingBrake, Color.parseColor("#EF4444"))
        drawLed(canvas, midX - w * 0.07f, ledY, "ENG", engineOn, Color.parseColor("#22C55E"))
        drawLed(canvas, midX, ledY, "L", lightsOn, Color.parseColor("#FACC15"))
        drawLed(canvas, midX + w * 0.07f, ledY, "HI", highBeamOn, Color.parseColor("#38BDF8"))
        drawLed(canvas, midX + w * 0.14f, ledY, "CC", cruiseOn, Color.parseColor("#A855F7"))
    }

    private fun drawLed(canvas: Canvas, x: Float, y: Float, label: String, on: Boolean, activeColor: Int) {
        subPaint.color = if (on) activeColor else Color.parseColor("#334155")
        subPaint.isFakeBoldText = on
        canvas.drawText(label, x, y, subPaint)
    }

    private fun drawDial(canvas: Canvas, cx: Float, cy: Float, r: Float, ratio: Float, centerLabel: String, accent: Int) {
        arcPaint.color = Color.parseColor("#1E293B")
        rect.set(cx - r, cy - r, cx + r, cy + r)
        canvas.drawArc(rect, 140f, 260f, false, arcPaint)

        arcPaint.color = accent
        canvas.drawArc(rect, 140f, 260f * ratio.coerceIn(0f, 1f), false, arcPaint)

        val deg = 140f + 260f * ratio.coerceIn(0f, 1f)
        val rad = Math.toRadians(deg.toDouble())
        val nx = cx + (r * 0.78f * cos(rad)).toFloat()
        val ny = cy + (r * 0.78f * sin(rad)).toFloat()
        canvas.drawLine(cx, cy, nx, ny, needlePaint)

        textPaint.color = Color.parseColor("#F8FAFC")
        textPaint.textSize = (r * 0.42f).coerceIn(11f, 22f)
        canvas.drawText(centerLabel, cx, cy + r * 0.65f, textPaint)
    }
}
