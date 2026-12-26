import Toybox.Test;
import Toybox.Lang;

(:test)
function singleBoardDelay(logger) {
    var l=new Link(), r=l.receivers;
    Test.assert(l.universal() && !l.secure());
    Test.assert(!l.acceptsName(null) && !l.acceptsName("AR-M5") && !l.acceptsName("AR00000G"));
    r.observe("AR123ABC",100,-56,null);
    r.observe("AR123ABC",1300,-67,null);
    Test.assert(r.rows.size()==1 && r.candidate(3099)==null);
    Test.assert(r.candidate(3100).equals("AR123ABC"));
    Test.assert(r.candidate(6300)==null);
    return true;
}

(:test)
function unplugDoesNotSelectNeighbor(logger) {
    var l=new Link(), r=l.receivers;
    r.observe("AR111111",0,-70,null);
    r.observe("AR222222",100,-50,null);
    Test.assert(r.manual && r.candidate(3400)==null);
    r.observe("AR111111",4100,-40,null);
    Test.assert(r.candidate(5200)==null && r.rows.size()==1);
    r.observe("AR222222",6000,-55,null);
    Test.assert(r.manual && r.rows.size()==2);
    r.expire(12000);
    Test.assert(r.rows.size()==0 && r.manual);
    return true;
}

(:test)
function receiverMemoryAfterFrame(logger) {
    var l=new Link(), r=l.receivers, status=m5Status(0);
    r.selected="AR111111";
    status[0]=4; status[9]=14;
    Test.assert(l.verifyStatus(status) && r.saved==null);
    feedM5(l,m81seq30(),1000);
    Test.assert(r.saved.equals("AR111111"));
    r.observe("AR222222",1100,-30,null);
    Test.assert(r.candidate(5000)==null);
    r.observe("AR111111",5100,-90,null);
    Test.assert(r.candidate(5100).equals(r.saved));
    l.drop("Retry");
    Test.assert(!l.frames.validNow && r.saved.equals("AR111111"));
    return true;
}

(:test)
function receiverTapDuringRemoval(logger) {
    var l=new Link(), r=l.receivers, field=new BridgeField(l);
    var dc=Toybox.Graphics.createBufferedBitmap({:width=>246,:height=>322}).get().getDc();
    l.setPhase("Scan");
    r.observe("AR111111",0,-70,null);
    r.observe("AR222222",100,-50,null);
    field.tapHeight=322;
    field.drawReceivers(dc,300);
    Test.assert((field.painted as Array)[0].equals("AR222222"));
    r.observe("AR111111",4500,-60,null);
    Test.assert(field.tapReceiver(80,5200));
    Test.assert(l.phase.equals("Scan") && r.selected==null);
    return true;
}

(:test)
function openReconnectDeadline(logger) {
    var l=new Link();
    l.registered=true;
    l.setPhase("Reconnect");
    l.poll(l.since+29999);
    Test.assert(l.phase.equals("Reconnect"));
    l.poll(l.since+30000);
    Test.assert(l.phase.equals("Retry"));
    return true;
}
