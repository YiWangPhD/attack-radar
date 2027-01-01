import Toybox.Lang;
import Toybox.Test;
import Toybox.Graphics;
import Toybox.System;

// Mock only the physical GATT operations, use the production state machine.
(:test)
class OfflineLink extends Link {
    var requested;
    function initialize() {
        Link.initialize();
        remember=false;
        registered=true;
    }
    function subscribe(uuid) { requested=uuid; }
    function readStatus() { setPhase("Read"); }
    function connectV5() {
        readStatus();
        statusRead(true,M90Vectors.status());
        Test.assert(phase.equals("Status") && requested.equals(STATUS));
        subscribed(STATUS,true);
        Test.assert(phase.equals("Notify") && requested.equals(DATA));
        subscribed(DATA,true);
        Test.assert(phase.equals("Stream"));
    }
    function inject(i,now) {
        var packets=M90Vectors.packets(i) as Array;
        for (var j=0;j<packets.size();j++) { receivePacket(packets[j],now); }
    }
}

(:test)
class RegistrationLink extends Link {
    var requests=0;
    function initialize() { Link.initialize(); }
    function requestProfile() { requests++; }
    function scan() { setPhase("Scan"); }
}

(:test)
function retryRegistration(logger) {
    var l=new RegistrationLink();
    l.begin();
    l.poll(l.since+14999);
    Test.assert(l.requests==1 && l.phase.equals("Init"));
    l.poll(l.since+15000);
    l.poll(l.since+3000);
    Test.assert(l.requests==2);
    l.registrationFailed();
    l.poll(l.since+6000);
    l.poll(l.since+15000);
    l.poll(l.since+60000);
    Test.assert(l.requests==3 && l.phase.equals("Reload BLE"));
    l.onProfileRegister(l.SERVICE,Toybox.BluetoothLowEnergy.STATUS_SUCCESS);
    Test.assert(l.registered && l.phase.equals("Scan"));
    return true;
}

(:test)
function frameAge(logger) {
    var l=new OfflineLink();
    l.connectV5();
    l.inject(0,1000);
    l.inject(1,2000); // 500 ms behind the established board clock
    Test.assert(l.frames.arrival==1000);
    l.inject(2,2100);
    Test.assert(l.frames.arrival==2100 && !l.frames.fresh(3500));
    var p=M90Vectors.packets(3) as Array;
    l.receivePacket(p[0],2500);
    for (var i=1;i<p.size();i++) { l.receivePacket(p[i],3000); }
    Test.assert(l.frames.arrival==2100);
    return true;
}

(:test)
function chooseReceiver(logger) {
    var l=new OfflineLink(), list=l.receivers;
    list.observe("AR111111",100,-70,null);
    Test.assert(list.candidate(3099)==null && list.candidate(3100).equals("AR111111"));
    list.observe("AR222222",3200,-50,null);
    Test.assert(list.manual && list.candidate(3200)==null);
    l.setPhase("Scan");
    var field=new LiveField(l);
    var buf=Graphics.createBufferedBitmap({:width=>246,:height=>322,:colorDepth=>1}).get();
    field.drawLive(buf.getDc(),3300);
    Test.assert((field.painted as Array)[0].equals("AR222222"));
    list.observe("AR111111",7000,-75,null);
    Test.assert(field.tapReceiver(80,8300) && list.selected==null);
    list.manual=false;
    list.saved="AR111111";
    l.offlineSince=0;
    field.drawLive(buf.getDc(),30001);
    Test.assert(field.tapReceiver(318,30001) && list.manual);
    return true;
}

(:test)
function liveDisplay(logger) {
    var l=new OfflineLink();
    l.receivers.selected="AR113355";
    l.connectV5();
    var cfg=System.getDeviceSettings();
    var buf=Graphics.createBufferedBitmap({:width=>cfg.screenWidth,:height=>cfg.screenHeight,:colorDepth=>1}).get();
    var field=new LiveField(l);
    l.history.sample(1000,1001,250,91);
    var parts=M90Vectors.packets(1) as Array;
    for (var i=0;i<7;i++) { l.receivePacket(parts[i],1100); }
    Test.assert(l.history.matched==null && l.receivers.saved==null);
    l.receivePacket(parts[7],1110);
    var screen=l.history.matched as DisplaySnapshot;
    Test.assert(l.receivers.saved.equals("AR113355") && screen.peers.size()==5);
    Test.assert(screen.localRider.label.equals("ME") && screen.localRider.behavior==5);
    Test.assert(screen.localRider.watts==250 && screen.average.watts==270);
    field.drawLive(buf.getDc(),1200);
    l.inject(2,1600);
    l.inject(3,2100);
    screen=l.history.matched as DisplaySnapshot;
    Test.assert(screen.localRider.behavior==0 && screen.peers[0].label.equals("P03"));
    Test.assert(screen.peers[0].watts==510);
    field.drawLive(buf.getDc(),2200);
    Test.assert(field.table.missingLabels==0);
    l.inject(0,2500); // late frame before wrap
    Test.assert(l.frames.arrival==2100);
    l.poll(5100);
    Test.assert(l.history.matched==null && !l.frames.validNow);
    l.poll(10101);
    Test.assert(l.phase.equals("Read") && l.resubscribed);
    l.connectV5();
    l.inject(0,11000);
    Test.assert(!l.resubscribed && l.history.matched.peers.size()==0);
    return true;
}

(:test)
function reconnectIsolation(logger) {
    var l=new OfflineLink();
    var wrong=M90Vectors.status() as ByteArray;
    wrong[0]=4;
    l.statusRead(true,wrong);
    Test.assert(l.phase.equals("Wrong") && l.frames.sid==null);
    l.connectV5();
    var stale=M90Vectors.packets(0) as Array;
    l.receivePacket(stale[0],100);
    l.receivePacket(stale[1],3100);
    Test.assert(l.history.matched==null);
    l.inject(1,3200);
    Test.assert(l.history.matched!=null);
    var changed=M90Vectors.status() as ByteArray;
    changed[6]=99;
    Test.assert(l.verifyStatus(changed) && l.history.matched==null);
    l.inject(2,3500);
    Test.assert(l.history.matched==null);
    l.setPhase("Reconnect");
    l.poll(l.since+29999);
    Test.assert(l.phase.equals("Reconnect"));
    l.poll(l.since+30000);
    Test.assert(l.phase.equals("Retry") && l.frames.sid==null);
    l.connectV5();
    l.poll(l.since+8001);
    Test.assert(l.resubscribed);
    l.connectV5();
    l.poll(l.since+8001);
    Test.assert(l.phase.equals("Retry"));
    return true;
}
