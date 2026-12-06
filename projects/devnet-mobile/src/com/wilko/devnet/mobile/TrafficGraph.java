package com.wilko.devnet.mobile;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.DashPathEffect;
import android.graphics.Paint;
import android.graphics.Path;
import android.view.View;
import java.util.ArrayDeque;

final class TrafficGraph extends View {
    static final int DOWN = 0xff75dec6, UP = 0xffffbf78;
    private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final ArrayDeque<DeviceTraffic.Point> points;
    private final float density;
    private final DashPathEffect dashed;

    TrafficGraph(Context context, ArrayDeque<DeviceTraffic.Point> points) {
        super(context);
        this.points = points;
        density = getResources().getDisplayMetrics().density;
        dashed = new DashPathEffect(new float[]{6*density, 4*density}, 0);
        setContentDescription("Live download and upload graph for the last 60 seconds");
        setBackgroundColor(0xff142238);
    }

    @Override protected void onDraw(Canvas c) {
        super.onDraw(c);
        float left = 12*density, right = getWidth()-left, top = 25*density, bottom = getHeight()-24*density;
        double peak = 0.01;
        for (DeviceTraffic.Point p : points)
            if (Double.isFinite(p.down)) peak = Math.max(peak, Math.max(p.down, p.up));
        double unit = Math.pow(10, Math.floor(Math.log10(peak)));
        double ceiling = Math.ceil(peak / unit) * unit;
        paint.setStyle(Paint.Style.FILL); paint.setPathEffect(null); paint.setStrokeWidth(density);
        paint.setColor(0xff40516b);
        for (int i=0; i<=2; i++) {
            float y = top + (bottom-top)*i/2;
            c.drawLine(left, y, right, y, paint);
        }
        paint.setColor(0xffc1d0e3); paint.setTextSize(12*density);
        paint.setTextAlign(Paint.Align.LEFT);
        c.drawText(DeviceTraffic.rate(ceiling), left, top-6*density, paint);
        c.drawText("−60 s", left, bottom+16*density, paint);
        paint.setTextAlign(Paint.Align.RIGHT);
        c.drawText("Now", right, bottom+16*density, paint);
        if (points.isEmpty()) return;
        double end = points.peekLast().time;
        for (int series=0; series<2; series++) {
            Path path = new Path();
            boolean joined = false;
            float xLast = 0, yLast = 0;
            for (DeviceTraffic.Point p : points) {
                double value = series == 0 ? p.down : p.up;
                if (!Double.isFinite(value)) { joined = false; continue; }
                xLast = right - (float)((end-p.time)/DeviceTraffic.WINDOW_SECONDS)*(right-left);
                yLast = bottom - (float)(value/ceiling)*(bottom-top);
                if (joined) path.lineTo(xLast, yLast); else path.moveTo(xLast, yLast);
                joined = true;
            }
            paint.setColor(series == 0 ? DOWN : UP);
            paint.setStyle(Paint.Style.STROKE); paint.setStrokeWidth(2.4f*density);
            paint.setPathEffect(series == 0 ? null : dashed);
            c.drawPath(path, paint);
            paint.setStyle(Paint.Style.FILL); paint.setPathEffect(null);
            if (joined) c.drawCircle(xLast, yLast, 2.7f*density, paint);
        }
    }
}
