import Toybox.Test;

(:test)
function radarBoardSelection(logger) {
    var l=new Link();
    Test.assert(l.secure() && l.acceptsName(RADAR_NAME));
    Test.assert(!l.acceptsName(null) && !l.acceptsName("") && !l.acceptsName("AR-M5"));
    Test.assert(!l.acceptsName(RADAR_NAME+"x"));
    return true;
}

(:test)
function radarTimeouts(logger) {
    var l=new Link();
    l.registered=true;
    l.setPhase("Bond");
    l.poll(l.since+59999);
    Test.assert(l.phase.equals("Bond"));
    l.poll(l.since+60000);
    Test.assert(l.phase.equals("PIN"));
    l.poll(l.since+29999);
    Test.assert(l.phase.equals("PIN"));
    l.setPhase("Reconnect");
    l.poll(l.since+29999);
    Test.assert(l.phase.equals("Reconnect"));
    l.poll(l.since+30000);
    Test.assert(l.phase.equals("Retry"));
    return true;
}

(:test)
function radarStall(logger) {
    var l=new Link();
    l.registered=true;
    l.resubscribed=true;
    l.setPhase("Stream");
    l.poll(l.since+8000);
    Test.assert(l.phase.equals("Stream"));
    l.poll(l.since+8001);
    Test.assert(l.phase.equals("Retry") && !l.resubscribed);
    return true;
}
