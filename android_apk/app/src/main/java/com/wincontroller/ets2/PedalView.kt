package com.wincontroller.ets2

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.RectF
import android.graphics.Shader
import android.util.AttributeSet
import android.view.MotionEvent
import android.view.View

class PedalView @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null
) : View(context, attrs) {

    var isGas: Boolean = true
    var label: String = "GAS"
    var onPedal: ((Float) -> Unit)? = null

    private var pressure = 0f  // 0.0 .. 1.0
    private val rect = RectF()
    private val fillRect = RectF()

    private val wellPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#0B0F17")
        style = Paint.Style.FILL
    }
    private val framePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#334155")
        style = Paint.Style.STROKE
        strokeWidth = 3f
    }
    private val platePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.FILL
    }
    private val gripPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#0F172A")
        style = Paint.Style.FILL
    }
    private val barPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.FILL
    }
    private val textPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#F8FAFC")
        textAlign = Paint.Align.CENTER
        isFakeBoldText = true
    }

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        val w = width.toFloat()
        val h = height.toFloat()
        val pad = 6f

        // Dark footwell background
        rect.set(pad, pad, w - pad, h - pad)
        canvas.drawRoundRect(rect, 18f, 18f, wellPaint)
        canvas.drawRoundRect(rect, 18f, 18f, framePaint)

        // Glowing analog pressure fill bar from bottom
        val accent = if (isGas) Color.parseColor("#22C55E") else Color.parseColor("#EF4444")
        if (pressure > 0.02f) {
            barPaint.color = accent
            barPaint.alpha = 90
            val fillTop = h - pad - (h - pad * 2f) * pressure
            fillRect.set(pad + 2f, fillTop, w - pad - 2f, h - pad - 2f)
            canvas.drawRoundRect(fillRect, 14f, 14f, barPaint)
        }

        // Metallic pedal plate (shifts slightly downward when pressed)
        val pressOffset = pressure * 14f
        val plateMarginX = if (isGas) w * 0.16f else w * 0.10f
        val plateTop = pad + 14f + pressOffset
        val plateBottom = h - pad - 18f + pressOffset * 0.4f
        rect.set(plateMarginX, plateTop, w - plateMarginX, plateBottom)

        platePaint.shader = LinearGradient(
            rect.left, rect.top, rect.right, rect.bottom,
            Color.parseColor("#64748B"), Color.parseColor("#1E293B"),
            Shader.TileMode.CLAMP
        )
        canvas.drawRoundRect(rect, 14f, 14f, platePaint)

        // Rubber anti-slip horizontal ribs
        val ribCount = if (isGas) 6 else 4
        val span = (rect.height() - 56f).coerceAtLeast(20f)
        for (i in 0 until ribCount) {
            val ry = rect.top + 18f + (span / ribCount) * i
            fillRect.set(rect.left + 10f, ry, rect.right - 10f, ry + 7f)
            canvas.drawRoundRect(fillRect, 4f, 4f, gripPaint)
        }

        // Accent LED strip + Label
        barPaint.color = accent
        barPaint.alpha = if (pressure > 0.05f) 255 else 150
        fillRect.set(rect.left + 12f, rect.bottom - 30f, rect.right - 12f, rect.bottom - 24f)
        canvas.drawRoundRect(fillRect, 3f, 3f, barPaint)

        textPaint.textSize = (w * 0.19f).coerceIn(18f, 28f)
        canvas.drawText(label, w / 2f, rect.bottom - 6f, textPaint)
    }

    override fun onTouchEvent(event: MotionEvent): Boolean {
        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN, MotionEvent.ACTION_MOVE -> {
                // Higher finger position = higher throttle/brake pressure (min 0.45 on tap so quick taps work!)
                val raw = 1f - (event.y / height.toFloat().coerceAtLeast(1f))
                pressure = raw.coerceIn(0.45f, 1f)
                invalidate()
                onPedal?.invoke(pressure)
            }
            MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                pressure = 0f
                invalidate()
                onPedal?.invoke(0f)
            }
        }
        return true
    }
}
