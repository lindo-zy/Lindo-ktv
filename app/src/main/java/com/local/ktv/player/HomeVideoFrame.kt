package com.local.ktv.player

import android.content.Context
import android.util.AttributeSet
import android.widget.FrameLayout

/** Keeps the home playback anchor within the space left above its song details. */
class HomeVideoFrame(context: Context, attrs: AttributeSet) : FrameLayout(context, attrs) {
    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        val availableWidth = MeasureSpec.getSize(widthMeasureSpec)
        val availableHeight = MeasureSpec.getSize(heightMeasureSpec)
        val width = minOf(availableWidth, availableHeight * 16 / 9)
        super.onMeasure(
            MeasureSpec.makeMeasureSpec(width, MeasureSpec.EXACTLY),
            MeasureSpec.makeMeasureSpec(width * 9 / 16, MeasureSpec.EXACTLY),
        )
    }
}
