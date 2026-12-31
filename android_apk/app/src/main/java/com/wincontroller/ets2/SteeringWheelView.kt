package com.wincontroller.ets2

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.DashPathEffect
import android.graphics.Paint
import android.graphics.RadialGradient
import android.graphics.RectF
import android.graphics.Shader
import android.util.AttributeSet
import android.view.MotionEvent
import android.view.View
import kotlin.math.atan2
import kotlin.math.hypot
import kotlin.math.min

class SteeringWheelView @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null
) : View(context, attrs) {

    var onSteer: ((Float) -> Unit)? = null
    var onHorn: ((Boolean) -> Unit)? = null
    var isTouched = false
        private set

    private var steerValue = 0f          // -1.0 .. +1.0
    private var lastAngleDeg = 0f
    private var pressingHorn = false

    private val rimOuterPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#181C22")
        style = Paint.Style.STROKE
    }
    private val rimHighlightPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#303846")
        style = Paint.Style.STROKE
    }
    private val stitchPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#D97706")
        style = Paint.Style.STROKE
        strokeWidth = 3f
        pathEffect = DashPathEffect(floatArrayOf(10f, 10f), 0f)
    }
    private val topMarkerPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#EF4444")
        style = Paint.Style.STROKE
        strokeCap = Paint.Cap.BUTT
    }
    private val spokePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#475569")
        style = Paint.Style.STROKE
        strokeCap = Paint.Cap.ROUND
    }
    private val spokeTrimPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#94A3B8")
        style = Paint.Style.STROKE
        strokeCap = Paint.Cap.ROUND
    }
    private val hubPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.FILL
    }
    private val hubRingPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#F59E0B")
        style = Paint.Style.STROKE
        strokeWidth = 4f
    }
    private val hubTextPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#F8FAFC")
        textAlign = Paint.Align.CENTER
        isFakeBoldText = true
    }
    private val arcRect = RectF()

    fun setExternalSteer(value: Float) {
        if (!isTouched) {
            steerValue = value.coerceIn(-1f, 1f)
            invalidate()
        }
    }

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        val cx = width / 2f
        val cy = height / 2f
        val radius = min(width, height) * 0.42f
        val rimThick = radius * 0.19f
        val hubRadius = radius * 0.30f

        canvas.save()
        canvas.rotate(steerValue * 210f, cx, cy)

        // 3 metallic spokes (left, right, bottom)
        spokePaint.strokeWidth = rimThick * 0.95f
        spokeTrimPaint.strokeWidth = rimThick * 0.32f
        canvas.drawLine(cx - radius + rimThick * 0.4f, cy + radius * 0.08f, cx - hubRadius * 0.6f, cy, spokePaint)
        canvas.drawLine(cx + radius - rimThick * 0.4f, cy + radius * 0.08f, cx + hubRadius * 0.6f, cy, spokePaint)
        canvas.drawLine(cx, cy + hubRadius * 0.6f, cx, cy + radius - rimThick * 0.4f, spokePaint)

        canvas.drawLine(cx - radius + rimThick * 0.55f, cy + radius * 0.08f, cx - hubRadius * 0.7f, cy, spokeTrimPaint)
        canvas.drawLine(cx + radius - rimThick * 0.55f, cy + radius * 0.08f, cx + hubRadius * 0.7f, cy, spokeTrimPaint)
        canvas.drawLine(cx, cy + hubRadius * 0.7f, cx, cy + radius - rimThick * 0.55f, spokeTrimPaint)

        // Leather wheel rim + inner highlight + amber stitching
        rimOuterPaint.strokeWidth = rimThick
        canvas.drawCircle(cx, cy, radius, rimOuterPaint)

        rimHighlightPaint.strokeWidth = rimThick * 0.25f
        canvas.drawCircle(cx, cy, radius - rimThick * 0.16f, rimHighlightPaint)
        canvas.drawCircle(cx, cy, radius - rimThick * 0.32f, stitchPaint)

        // Red 12-o'clock centering stripe
        topMarkerPaint.strokeWidth = rimThick * 1.02f
        arcRect.set(cx - radius, cy - radius, cx + radius, cy + radius)
        canvas.drawArc(arcRect, -95f, 10f, false, topMarkerPaint)

        // Center Horn Hub
        hubPaint.shader = RadialGradient(
            cx - hubRadius * 0.25f,
            cy - hubRadius * 0.25f,
            hubRadius * 1.3f,
            if (pressingHorn) Color.parseColor("#B45309") else Color.parseColor("#334155"),
            Color.parseColor("#0F172A"),
            Shader.TileMode.CLAMP
        )
        canvas.drawCircle(cx, cy, hubRadius, hubPaint)
        canvas.drawCircle(cx, cy, hubRadius * 0.84f, hubRingPaint)

        hubTextPaint.textSize = hubRadius * 0.36f
        canvas.drawText("HORN", cx, cy + hubTextPaint.textSize * 0.35f, hubTextPaint)

        canvas.restore()
    }

    override fun onTouchEvent(event: MotionEvent): Boolean {
        val cx = width / 2f
        val cy = height / 2f
        val radius = min(width, height) * 0.42f
        val hubRadius = radius * 0.30f
        val dist = hypot(event.x - cx, event.y - cy)

        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                if (dist <= hubRadius) {
                    pressingHorn = true
                    invalidate()
                    onHorn?.invoke(true)
                    return true
                }
                isTouched = true
                lastAngleDeg = Math.toDegrees(atan2((event.y - cy).toDouble(), (event.x - cx).toDouble())).toFloat()
            }
            MotionEvent.ACTION_MOVE -> {
                if (pressingHorn) return true
                val currAngle = Math.toDegrees(atan2((event.y - cy).toDouble(), (event.x - cx).toDouble())).toFloat()
                var delta = currAngle - lastAngleDeg
                if (delta > 180f) delta -= 360f
                if (delta < -180f) delta += 360f
                lastAngleDeg = currAngle
                steerValue = (steerValue + delta / 210f).coerceIn(-1f, 1f)
                invalidate()
                onSteer?.invoke(steerValue)
            }
            MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                if (pressingHorn) {
                    pressingHorn = false
                    invalidate()
                    onHorn?.invoke(false)
                    return true
                }
                isTouched = false
                steerValue = 0f
                invalidate()
                onSteer?.invoke(0f)
            }
        }
        return true
    }
}
