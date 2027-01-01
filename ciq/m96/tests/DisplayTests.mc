import Toybox.Lang;
import Toybox.Test;
import Toybox.Graphics;
import Toybox.System;

(:test)
function dashboardCycle(logger) {
    var link=new Link();
    link.remember=false;
    link.receivers.selected="AR113355";
    link.verifyStatus(M90Vectors.status());
    link.setPhase("Stream");
    var field=new Dashboard96(link);
    var table=field.table as RadarTable;
    var cfg=System.getDeviceSettings();
    var buf=Graphics.createBufferedBitmap({:width=>cfg.screenWidth,:height=>cfg.screenHeight,:colorDepth=>1}).get();
    var dc=buf.getDc();
    var cases=[1,2,5];
    for (var i=0;i<cases.size();i++) {
        var t=1000+i*4000;
        link.history.sample(t,1001,250,91);
        var packets=M90Vectors.packets(cases[i]) as Array<ByteArray>;
        // Advance the synthetic board clock with the simulated arrival clock.
        var ms=60000+t;
        for (var b=0;b<4;b++) {
            packets[0][8+b]=(ms>>(8*b))&255;
            packets[0][16+b]=((ms/1000)>>(8*b))&255;
        }
        for (var j=0;j<packets.size();j++) { link.receivePacket(packets[j],t); }
        field.drawLive(dc,t);
        Test.assert(table.connected && table.missingLabels==0);
        if (dc.getWidth()==246) {
            Test.assert(!table.chart && table.limit==4 && table.idEnd>=56 && table.pitch>=43);
        }
        if (i==0) { Test.assert(table.loaded[4] && link.history.matched.peers.size()==5); }
        if (i==1) {
            field.drawLive(dc,t+3000);
            Test.assert(!table.connected);
            for (var k=0;k<12;k++) { Test.assert(!table.loaded[k]); }
            link.poll(t+3000);
        }
    }
    return true;
}
