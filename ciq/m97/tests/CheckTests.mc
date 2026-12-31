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
        for (var j=0;j<packets.size();j++) {
            if (i==2 && j==1) { continue; }
            var p=packets[j];
            p[2]=(65535+i)&255;
            p[3]=i==0 ? 255 : 0;
            l.receivePacket(p,times[i]);
        }
    }
    Test.assert(f.received==4 && f.skipped==1 && f.gapSeconds==6);
    view.drawLive(buf.getDc(),8875);
    Test.assert(view.table.connected && view.table.missingLabels==0);
    return true;
}
