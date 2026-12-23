import Toybox.Activity;
import Toybox.Graphics;
import Toybox.Test;
import Toybox.UserProfile;

(:test)
function ridePauseResumeStop(logger) {
    var f = new RadarField();
    var r = f.rider;
    var z = [95,115,135,155,175,195];
    r.update(1000, Activity.TIMER_STATE_OFF, null, null, null, null, z);
    f.onTimerStart();
    r.update(5000, Activity.TIMER_STATE_ON, 8.5, 135, 202, 87, z);
    Test.assert(f.timerLabel() == Rez.Strings.Riding && r.segment == 1);
    Test.assert(r.hrZone == 2 && r.intervalMs == null);
    f.onTimerPause();
    r.update(12000, Activity.TIMER_STATE_PAUSED, 0.0, 136, 0, 0, z);
    Test.assert(f.timerLabel() == Rez.Strings.Paused && r.segment == 2);
    Test.assert(r.hrZone == 3 && r.powerW == 0 && r.cadenceRpm == 0);
    f.onTimerResume();
    r.update(75000, Activity.TIMER_STATE_ON, 5.0, null, null, null, z);
    Test.assert(f.timerLabel() == Rez.Strings.Riding && r.segment == 3);
    Test.assert(r.intervalMs == null && r.gaps == 0 && r.hrZone == null);
    r.update(76000, Activity.TIMER_STATE_ON, 5.5, 121, 150, 71, z);
    Test.assert(r.intervalMs == 1000 && r.hrZone == 2);
    f.onTimerStop();
    r.update(79000, Activity.TIMER_STATE_STOPPED, null, null, null, null, z);
    Test.assert(f.timerLabel() == Rez.Strings.Stopped && r.segment == 4);
    Test.assert(r.gaps == 0 && r.maxInterval == 1000 && r.samples == 6);
    f.onTimerReset();
    Test.assert(f.rider.samples == 0 && f.rider.maxInterval == 0);
    return true;
}

(:test)
function zoneSweepAndSignalLoss(logger) {
    var f = new RadarField();
    var r = f.rider;
    var z = [95,115,135,155,175,195];
    r.zoneSport = UserProfile.HR_ZONE_SPORT_GENERIC;
    r.profileStatus = :ok;
    Test.assert(f.profileLabel() == Rez.Strings.Generic);
    for (var bpm = 1; bpm <= 255; ++bpm) {
        r.classify(bpm, z);
        if (bpm < 95 || bpm > 195) {
            Test.assert(r.hrZone == null);
            Test.assert(f.zoneLabel() == (bpm < 95 ? Rez.Strings.Below : Rez.Strings.Above));
        } else {
            var expected = bpm == 95 ? 1 : 1 + (bpm-96)/20;
            Test.assert(r.hrZone == expected && f.zoneLabel() == Rez.Strings.Zone);
        }
    }
    r.classify(150, z);
    r.classify(null, z);
    Test.assert(r.hrZone == null && f.zoneLabel() == Rez.Strings.MissingHr);
    r.profileStatus = :read_error;
    r.classify(150, null);
    Test.assert(r.hrZone == null && f.zoneLabel() == Rez.Strings.Error);
    r.profileStatus = :invalid;
    r.classify(150, []);
    Test.assert(r.hrZone == null && f.zoneLabel() == Rez.Strings.MissingZones);
    r.profileStatus = :ok;
    r.classify(150, z);
    Test.assert(r.hrZone == 3 && f.zoneLabel() == Rez.Strings.Zone);
    return true;
}

(:test)
function renderBeforeCompute(logger) {
    var canvas = Graphics.createBufferedBitmap({:width=>246, :height=>322}).get();
    var dc = canvas.getDc();
    var f = new RadarField();
    f.onShow();
    Test.assert(f.timerLabel() == Rez.Strings.Unknown);
    f.onUpdate(dc);
    f.rider.update(1000, null, null, 135, null, null, null);
    f.onUpdate(dc);
    f.rider.update(2000, Activity.TIMER_STATE_OFF, null, 135, null, null, null);
    Test.assert(f.timerLabel() == Rez.Strings.Ready);
    f.onUpdate(dc);
    f.onTimerReset();
    Test.assert(f.timerLabel() == Rez.Strings.Unknown);
    f.onUpdate(dc);
    return true;
}

(:test)
function sensorAddedOffPage(logger) {
    var canvas = Graphics.createBufferedBitmap({:width=>246, :height=>322}).get();
    var dc = canvas.getDc();
    var f = new RadarField();
    var z = [95,115,135,155,175,195];
    f.onShow();
    f.rider.zoneSport = UserProfile.HR_ZONE_SPORT_BIKING;
    f.rider.profileStatus = :ok;
    f.rider.update(1000, 0, 0.9, null, null, null, z);
    f.onUpdate(dc);
    var inputs = [80, 95, 138, null, 210, 110];
    for (var i=0; i<inputs.size(); i++) {
        f.onHide();
        f.rider.update(2000+i*1000, 0, null, inputs[i], null, null, z);
        f.onShow();
        f.onUpdate(dc);
        Test.assert(f.rider.hrBpm == inputs[i]);
    }
    Test.assert(f.rider.hrZone == 1 && f.rider.samples == 7);
    return true;
}

// Synthetic boundaries matching the simulator's Biking profile at M2 validation.
(:test)
function bikingBoundaries(logger) {
    var r = new Rider();
    var z = [128,153,179,204,230,255];
    r.classify(127, z);
    Test.assert(r.zoneStatus == :below && r.hrZone == null);
    for (var i=1; i<=5; i++) {
        r.classify(i == 1 ? z[0] : z[i-1]+1, z);
        Test.assert(r.zoneStatus == :ok && r.hrZone == i);
        r.classify(z[i], z);
        Test.assert(r.hrZone == i);
    }
    r.classify(256, z);
    Test.assert(r.zoneStatus == :above && r.hrZone == null);
    return true;
}

(:test)
function missingAndChangedZones(logger) {
    var r = new Rider();
    r.classify(145, [95,115,135,155,175,195]);
    Test.assert(r.hrZone == 3);
    r.classify(145, [128,153,179,204,230,255]);
    Test.assert(r.hrZone == 1);
    r.classify(null, [128,153,179,204,230,255]);
    Test.assert(r.zoneStatus == :missing_hr && r.hrZone == null);
    var invalid = [null, [], [90,120,130,140,150], [90,120,120,140,150,160],
                   [90,120,130,125,150,160], [90,120,130,null,150,160],
                   [0,120,130,140,150,160]];
    for (var i=0; i<invalid.size(); i++) {
        r.classify(145, invalid[i]);
        Test.assert(r.zoneStatus == :missing_zones && r.hrZone == null);
    }
    return true;
}

(:test)
function nativeZerosAndUnits(logger) {
    var r = new Rider();
    r.update(10, 3, 8.5, 145, 204, 86, [95,115,135,155,175,195]);
    Test.assert(r.speedText().equals("30.6") && r.speedMps == 8.5);
    Test.assert(r.powerW == 204 && r.cadenceRpm == 86 && r.hrBpm == 145);
    r.update(1023, 3, 0.0, null, 0, 0, null);
    Test.assert(r.intervalMs == 1013 && r.speedText().equals("0.0"));
    Test.assert(r.powerW == 0 && r.cadenceRpm == 0 && r.hrZone == null);
    r.update(2001, 3, null, null, null, null, null);
    Test.assert(r.powerW == null && r.cadenceRpm == null && r.speedText().equals("--"));
    return true;
}

(:test)
function timerAndGaps(logger) {
    var r = new Rider();
    r.update(1000, 0, null, null, null, null, null);
    r.beginSegment();
    r.update(2000, 3, null, null, null, null, null);
    Test.assert(r.segment == 1 && r.intervalMs == null);
    r.update(3000, 2, null, null, null, null, null);
    Test.assert(r.timerState == 2 && r.intervalMs == null);
    r.update(5000, 3, null, null, null, null, null);
    Test.assert(r.segment == 3 && r.intervalMs == null);
    r.update(7000, 3, null, null, null, null, null);
    Test.assert(r.gaps == 1 && r.maxInterval == 2000);
    r.update(7100, 1, null, null, null, null, null);
    Test.assert(r.timerState == 1 && r.intervalMs == null);
    r.update(100, 1, null, null, null, null, null);
    Test.assert(r.intervalMs == null && r.samples == 7);
    return true;
}

(:test)
function hiddenCallbackAndReset(logger) {
    var f = new RadarField();
    f.onShow();
    f.compute(Activity.getActivityInfo());
    f.onHide();
    f.compute(Activity.getActivityInfo());
    f.onShow();
    f.compute(Activity.getActivityInfo());
    Test.assert(f.hiddenSamples == 1 && f.rider.samples == 3);
    Test.assert(f.rider.zoneSport == UserProfile.getCurrentSport());
    Test.assert(f.rider.profileStatus == :ok);
    f.onTimerReset();
    Test.assert(f.hiddenSamples == 0 && f.rider.samples == 0 && f.rider.edgeMs == null);
    return true;
}
