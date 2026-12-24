import Toybox.Activity;
import Toybox.AntPlus;
import Toybox.Application;
import Toybox.Graphics;
import Toybox.Lang;
import Toybox.WatchUi;

class MeterApp extends Application.AppBase {
    function initialize() { AppBase.initialize(); }
    function getInitialView() as [Views] or [Views, InputDelegates] {
        return [new MeterField()];
    }
}

class MeterReading {
    var status = "--", raw = null, candidate = null;

    function update(channel, number) {
        raw = number;
        candidate = null;
        status = "--";
        if (channel == AntPlus.DEVICE_STATE_TRACKING) {
            status = "TRACKING";
            if (number != null && number > 0) { candidate = number; }
        } else if (channel == AntPlus.DEVICE_STATE_SEARCHING) {
            status = "SEARCHING";
        } else if (channel == AntPlus.DEVICE_STATE_CLOSED) {
            status = "CLOSED";
        } else if (channel == AntPlus.DEVICE_STATE_DEAD) {
            status = "DEAD";
        }
    }

    function poll(meter) {
        try {
            var snapshot = meter.getDeviceState();
            if (snapshot == null) { update(null, null); }
            else { update(snapshot.state, snapshot.deviceNumber); }
        } catch (ex) {
            update(null, null);
            status = "ERROR";
        }
    }

    function valueText(v) {
        return v == null ? "--" : v.toString();
    }
}

class MeterField extends WatchUi.DataField {
    var meter, power, cadence;
    var reading = new MeterReading();

    function initialize() {
        DataField.initialize();
        try { meter = new AntPlus.BikePower(null); }
        catch (ex) { reading.status = "INIT ERROR"; }
    }

    function compute(info as Activity.Info) as Void {
        power = info.currentPower;
        cadence = info.currentCadence;
        if (meter != null) { reading.poll(meter); }
    }

    function onUpdate(dc as Graphics.Dc) as Void {
        var w = dc.getWidth();
        var h = dc.getHeight();
        dc.setColor(Graphics.COLOR_BLACK, Graphics.COLOR_WHITE);
        dc.clear();
        var rows = ["M6.1 " + reading.status, "RAW " + reading.valueText(reading.raw),
                    "ID " + reading.valueText(reading.candidate),
                    reading.valueText(power) + " W   " + reading.valueText(cadence) + " rpm"];
        var font = Graphics.FONT_XTINY;
        var fonts = [Graphics.FONT_LARGE, Graphics.FONT_MEDIUM, Graphics.FONT_SMALL, Graphics.FONT_TINY];
        for (var i = 0; i < fonts.size(); i++) {
            if (dc.getFontHeight(fonts[i]) * rows.size() > h) { continue; }
            var fits = true;
            for (var j = 0; j < rows.size(); j++) {
                if (dc.getTextWidthInPixels(rows[j], fonts[i]) > w) { fits = false; break; }
            }
            if (fits) { font = fonts[i]; break; }
        }
        for (var k = 0; k < rows.size(); k++) {
            dc.drawText(w/2, (2*k+1)*h/8, font, rows[k],
                Graphics.TEXT_JUSTIFY_CENTER | Graphics.TEXT_JUSTIFY_VCENTER);
        }
    }
}
