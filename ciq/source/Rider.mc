import Toybox.Activity;
import Toybox.Lang;
import Toybox.System;
import Toybox.UserProfile;

// A2 uses actual compute timestamps. No FIT writes, BLE, storage or sensor scans.
class Rider {
    var edgeMs = null;
    var timerState = null;
    var speedMps = null;
    var hrBpm = null;
    var powerW = null;
    var cadenceRpm = null;
    var hrZone = null;
    var zoneStatus = :missing_hr;
    var zoneSport = null;
    var profileStatus = :unavailable;
    var intervalMs = null;
    var samples = 0;
    var segment = 0;
    var maxInterval = 0;
    var gaps = 0;

    function validZones(zones) {
        if (!(zones instanceof Lang.Array) || zones.size() != 6) { return false; }
        var prev = 0;
        for (var i = 0; i < 6; ++i) {
            var v = zones[i];
            if (!(v instanceof Lang.Number) || v <= prev) { return false; }
            prev = v;
        }
        return true;
    }

    function classify(bpm, zones) {
        hrZone = null;
        if (bpm == null) { zoneStatus = :missing_hr; return; }
        if (!(zones instanceof Lang.Array) || !validZones(zones)) { zoneStatus = :missing_zones; return; }
        if (bpm < zones[0]) { zoneStatus = :below; return; }
        for (var i = 1; i <= 5; ++i) {
            if (bpm <= zones[i]) {
                hrZone = i;
                zoneStatus = :ok;
                return;
            }
        }
        zoneStatus = :above;
    }

    function beginSegment() {
        // A timer event and the next Activity.Info can describe the same transition.
        if (edgeMs != null) { segment++; }
        edgeMs = null;
        intervalMs = null;
    }

    function speedText() {
        return speedMps == null ? "--" : (speedMps*3.6).format("%.1f");
    }

    function update(ms, state, speed, bpm, watts, rpm, zones) {
        if (timerState != state) { beginSegment(); }
        if (edgeMs != null) {
            intervalMs = ms - edgeMs;
            if (intervalMs < 0) {
                beginSegment();
            } else {
                if (intervalMs > maxInterval) { maxInterval = intervalMs; }
                if (intervalMs > 1500) { gaps++; }
            }
        }
        samples++;
        edgeMs = ms;
        timerState = state;
        speedMps = speed;
        hrBpm = bpm;
        powerW = watts;
        cadenceRpm = rpm;
        classify(bpm, zones);
    }

    function collect(info as Activity.Info) as Void {
        var now = System.getTimer();
        var zones = null;
        zoneSport = null;
        profileStatus = :unavailable;
        // Refresh on each callback, including the first sample after a profile change.
        try {
            if ((UserProfile has :getCurrentSport) && (UserProfile has :getHeartRateZones)) {
                zoneSport = UserProfile.getCurrentSport();
                if (zoneSport != null) {
                    zones = UserProfile.getHeartRateZones(zoneSport);
                    profileStatus = validZones(zones) ? :ok : :invalid;
                }
            }
        } catch (ex) {
            profileStatus = :read_error;
            zones = null;
        }
        update(now, info.timerState, info.currentSpeed, info.currentHeartRate,
               info.currentPower, info.currentCadence, zones);
    }
}
