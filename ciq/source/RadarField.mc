import Toybox.Activity;
import Toybox.Graphics;
import Toybox.System;
import Toybox.UserProfile;
import Toybox.WatchUi;

class RadarField extends WatchUi.DataField {
    const INK = 0x002B40;
    const MUTED = 0x335566;
    const PALE = 0xDDEEEE;
    const WHITE = 0xFFFFFF;
    const MINT = 0x55FFBB;
    var rider;
    var shown = false;
    var hiddenSamples = 0;

    function initialize() {
        DataField.initialize();
        rider = new Rider();
    }

    function compute(info as Activity.Info) as Void {
        rider.collect(info);
        if (!shown) { hiddenSamples++; }
        if (DEMO && (rider.samples == 1 || rider.samples % 10 == 0 ||
                     rider.intervalMs == null || rider.intervalMs > 1500)) {
            System.println("AR samples=" + rider.samples + " ms=" + rider.edgeMs +
                " dt=" + rider.intervalMs + " max=" + rider.maxInterval +
                " gaps=" + rider.gaps + " timer=" + rider.timerState +
                " hidden=" + hiddenSamples + " sport=" + rider.zoneSport);
        }
    }

    function onShow() as Void { shown = true; }
    function onHide() as Void { shown = false; }
    function onTimerReset() as Void { rider = new Rider(); hiddenSamples = 0; }
    function onTimerStart() as Void { rider.beginSegment(); }
    function onTimerStop() as Void { rider.beginSegment(); }
    function onTimerPause() as Void { rider.beginSegment(); }
    function onTimerResume() as Void { rider.beginSegment(); }

    function timerLabel() {
        // Edge can redraw before the first compute or immediately after reset.
        if (rider.timerState == null) { return Rez.Strings.Unknown; }
        switch (rider.timerState) {
            case Activity.TIMER_STATE_OFF: return Rez.Strings.Ready;
            case Activity.TIMER_STATE_STOPPED: return Rez.Strings.Stopped;
            case Activity.TIMER_STATE_PAUSED: return Rez.Strings.Paused;
            case Activity.TIMER_STATE_ON: return Rez.Strings.Riding;
        }
        return Rez.Strings.Unknown;
    }

    function zoneLabel() {
        switch (rider.zoneStatus) {
            case :missing_hr: return Rez.Strings.MissingHr;
            case :below: return Rez.Strings.Below;
            case :above: return Rez.Strings.Above;
            case :missing_zones:
                return rider.profileStatus == :invalid ? Rez.Strings.MissingZones : Rez.Strings.Error;
        }
        return Rez.Strings.Zone;
    }

    function profileLabel() {
        if (rider.profileStatus != :ok) { return Rez.Strings.MissingZones; }
        if (rider.zoneSport == UserProfile.HR_ZONE_SPORT_BIKING) { return Rez.Strings.Biking; }
        if (rider.zoneSport == UserProfile.HR_ZONE_SPORT_GENERIC) { return Rez.Strings.Generic; }
        return Rez.Strings.Other;
    }

    function text(dc, x, y, width, font, color, value) {
        if (dc.getTextWidthInPixels(value, font) > width) { font = Graphics.FONT_TINY; }
        if (dc.getTextWidthInPixels(value, font) > width) { font = Graphics.FONT_XTINY; }
        dc.setColor(color, Graphics.COLOR_TRANSPARENT);
        dc.drawText(x, y, font, value, Graphics.TEXT_JUSTIFY_CENTER | Graphics.TEXT_JUSTIFY_VCENTER);
    }

    function metric(dc, x, top, width, height, label, value, color) {
        text(dc, x, top+height*21/100, width-4, Graphics.FONT_TINY, MUTED, label);
        var font = height >= 76 ? Graphics.FONT_NUMBER_MILD : Graphics.FONT_MEDIUM;
        if (value == null || value instanceof Toybox.Lang.String) { font = Graphics.FONT_LARGE; }
        text(dc, x, top+height*66/100, width-4, font, color, value == null ? "--" : value.toString());
    }

    function onUpdate(dc as Graphics.Dc) as Void {
        var w = dc.getWidth();
        var h = dc.getHeight();
        var half = w/2;
        dc.setColor(INK, WHITE);
        dc.clear();
        if (w < 200 || h < 225) {
            text(dc, half, h/2, w-2, Graphics.FONT_TINY, INK, WatchUi.loadResource(Rez.Strings.Full));
            return;
        }
        var header = 33;
        var row = (h-header-27)/3;
        var bottom = header+3*row;
        dc.setColor(INK, Graphics.COLOR_TRANSPARENT);
        dc.fillRectangle(0, 0, w, header);
        text(dc, w/4, 16, half, Graphics.FONT_TINY, MINT, DEMO ? "AR  DEMO" : "AR  LIVE");
        text(dc, w*3/4, 16, half-2, Graphics.FONT_TINY, WHITE, WatchUi.loadResource(timerLabel()));
        dc.setColor(PALE, Graphics.COLOR_TRANSPARENT);
        dc.fillRectangle(0, header, w, row);
        dc.fillRectangle(half-1, header+row, 2, row*2);
        dc.fillRectangle(0, header+2*row, w, 2);
        dc.fillRectangle(0, bottom, w, h-bottom);
        text(dc, half, header+row/5, w, Graphics.FONT_TINY, MUTED,
             WatchUi.loadResource(Rez.Strings.Speed) + "  km/h");
        var speed = rider.speedMps;
        var value = rider.speedText();
        text(dc, half, header+row*65/100, w, row >= 76 && speed != null ?
             Graphics.FONT_NUMBER_MEDIUM : Graphics.FONT_LARGE, INK, value);
        metric(dc, w/4, header+row, half, row, WatchUi.loadResource(Rez.Strings.Heart)+" bpm", rider.hrBpm, 0xAA2233);
        metric(dc, w*3/4, header+row, half, row, WatchUi.loadResource(zoneLabel()),
               rider.hrZone == null ? null : "Z"+rider.hrZone, 0x006644);
        metric(dc, w/4, header+2*row, half, row, WatchUi.loadResource(Rez.Strings.Power)+" W", rider.powerW, INK);
        metric(dc, w*3/4, header+2*row, half, row, WatchUi.loadResource(Rez.Strings.Cadence)+" rpm", rider.cadenceRpm, INK);
        var dt = rider.intervalMs == null ? "--" : rider.intervalMs.toString();
        text(dc, half, (bottom+h)/2, w-2, Graphics.FONT_XTINY, INK,
            WatchUi.loadResource(profileLabel())+" / "+dt+" ms / #"+rider.samples);
    }
}
