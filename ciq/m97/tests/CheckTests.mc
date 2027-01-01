import Toybox.Lang;
import Toybox.Graphics;
import Toybox.Test;

(:test)
function checkCycle(logger) {
    var l=new Link();
    l.remember=false;
    var view=new CheckField(l);
    var f=view.stats;
    var buf=Graphics.createBufferedBitmap({:width=>246,:height=>322,:colorDepth=>1}).get();
    l.receivers.selected="AR113355";
    var times=[1000,1500,2000,2500,8500];
    for (var i=0;i<5;i++) {
        if (i==0 || i==4) {
            f.reset();
            l.verifyStatus(M90Vectors.status());
            l.setPhase("Stream");
        }
        var packets=M90Vectors.packets(1) as Array<ByteArray>;
        // Advance the synthetic board clock with the simulated arrival clock.
        var ms=60000+times[i];
        for (var b=0;b<4;b++) {
            packets[0][8+b]=(ms>>(8*b))&255;
            packets[0][16+b]=((ms/1000)>>(8*b))&255;
        }
        for (var j=0;j<packets.size();j++) {
            if (i==2 && j==1) { continue; }
            var p=packets[j];
            if (i==4 && j==1) { p[11]=1; }
            p[2]=(65535+i)&255;
            p[3]=i==0 ? 255 : 0;
            l.receivePacket(p,times[i]);
        }
    }
    Test.assert(f.received==4 && f.skipped==1 && f.gapSeconds==6);
    Test.assert(l.history.matched.heading.equals("NO SCAN"));
    view.drawLive(buf.getDc(),8875);
    Test.assert(view.table.connected && view.table.missingLabels==0);
    return true;
}
