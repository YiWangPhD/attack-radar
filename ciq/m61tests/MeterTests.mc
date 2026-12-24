import Toybox.Test;
import Toybox.AntPlus;
import Toybox.Lang;

class FakeMeter {
    var state, deviceNumber, missing = false, failed = false;
    function getDeviceState() {
        if (failed) { throw new Lang.Exception(); }
        return missing ? null : self;
    }
}

(:test)
function meterTransitions(logger) {
    var r = new MeterReading();
    var m = new FakeMeter();
    m.deviceNumber = 76543;
    var states = [AntPlus.DEVICE_STATE_SEARCHING, AntPlus.DEVICE_STATE_DEAD,
                  AntPlus.DEVICE_STATE_CLOSED, null];
    for (var i = 0; i < states.size(); i++) {
        m.state = AntPlus.DEVICE_STATE_TRACKING;
        r.poll(m);
        Test.assert(r.candidate == m.deviceNumber);
        m.state = states[i];
        r.poll(m);
        Test.assert(r.candidate == null && r.raw == m.deviceNumber);
    }
    m.state = AntPlus.DEVICE_STATE_TRACKING;
    r.poll(m);
    m.missing = true;
    r.poll(m);
    Test.assert(r.candidate == null && r.raw == null);
    m.missing = false;
    m.deviceNumber = 42;
    r.poll(m);
    Test.assert(r.candidate == 42);
    m.failed = true;
    r.poll(m);
    Test.assert(r.candidate == null && r.raw == null && r.status.equals("ERROR"));
    return true;
}

(:test)
function meterMissingValues(logger) {
    var r = new MeterReading();
    r.update(AntPlus.DEVICE_STATE_TRACKING, null);
    Test.assert(r.candidate == null);
    r.update(AntPlus.DEVICE_STATE_TRACKING, 0);
    Test.assert(r.candidate == null);
    Test.assert(r.valueText(null).equals("--") && r.valueText(0).equals("0"));
    return true;
}

// Synthetic IDs only. Edge retains the previous raw number after closing.
(:test)
function meterRoundTrip(logger) {
    var r = new MeterReading();
    var m = new FakeMeter();
    var ids = [101, 202, 101];
    for (var i = 0; i < ids.size(); i++) {
        m.state = AntPlus.DEVICE_STATE_TRACKING;
        m.deviceNumber = ids[i];
        r.poll(m);
        Test.assert(r.candidate == ids[i] && r.raw == ids[i]);
        m.state = AntPlus.DEVICE_STATE_CLOSED;
        r.poll(m);
        Test.assert(r.status.equals("CLOSED") && r.raw == ids[i] && r.candidate == null);
    }
    m.state = AntPlus.DEVICE_STATE_TRACKING;
    r.poll(m);
    m.deviceNumber = ids[1];
    r.poll(m);
    Test.assert(r.candidate == ids[1]);
    return true;
}
