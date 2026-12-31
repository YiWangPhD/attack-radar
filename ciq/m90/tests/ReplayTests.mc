import Toybox.Graphics;
import Toybox.Lang;
import Toybox.System;
import Toybox.Test;

(:test)
function m90Paint(logger) {
    var cfg=System.getDeviceSettings();
    var image=Graphics.createBufferedBitmap({:width=>cfg.screenWidth,:height=>cfg.screenHeight,:colorDepth=>1}).get();
    var table=new RadarTable(), replay=new M90Replay();
    for (var i=0;i<M90Vectors.COUNT;i++) {
        var page=replay.page(i) as DisplaySnapshot;
        Test.assert(page!=null);
        table.paint(image.getDc(),page);
        Test.assert(table.missingLabels==0);
        var peers=page.peers as Array<RiderDisplay>;
        if (i==0) { Test.assert(peers.size()==0 && page.average.watts==null); }
        if (i==1) {
            Test.assert(peers.size()==5 && page.localRider.behavior==5 && page.localRider.watts==250);
            Test.assert(peers[0].label.equals("P07") && peers[1].label.equals("P12"));
            Test.assert(peers[3].reception==WEAK && page.average.watts==270);
        }
        if (i==2) {
            Test.assert(peers.size()==5 && page.localRider.behavior==0 && page.localRider.mean60W==255);
            Test.assert(peers[0].label.equals("P03") && peers[0].historyW[58]==300);
            Test.assert(peers[1].behavior==5 && peers[1].historyW[58]==620);
        }
        if (i==3) {
            Test.assert(peers[0].historyW[58]==300 && peers[0].historyW[59]==510);
            Test.assert(page.localRider.mean60W==260 && (page.average as RiderDisplay).historyW[58]==270);
        }
        if (i==4) { Test.assert(peers.size()==2 && peers[0].watts==0 && peers[1].rpm==null); }
        if (i==5) { Test.assert(page.heading.equals("EV 8") && peers.size()==5); }
        System.println("M90 painted "+i+" "+page.heading+" peers="+peers.size());
    }
    return true;
}

(:test)
function m90Assembly(logger) {
    var a=new FrameAssembler();
    var old=M90Vectors.packets(1) as Array;
    Test.assert(a.push(old[0])==null && a.acceptStatus(M90Vectors.status()));
    // Incomplete 65535, then reverse order 0 with a duplicate and late fragment.
    for (var i=0;i<7;i++) { Test.assert(a.push(old[i])==null); }
    var next=M90Vectors.packets(2) as Array;
    Test.assert(a.push(next[7])==null && a.push(next[7])==null && a.push(old[7])==null);
    for (var j=6;j>0;j--) { Test.assert(a.push(next[j])==null); }
    var frame=a.push(next[0]) as BoardSnapshot;
    Test.assert(frame!=null && frame.seq==0 && frame.rows.size()==6 && a.push(next[0])==null);
    var wrong=M90Vectors.packets(3) as Array<ByteArray>;
    wrong[3][6]=wrong[2][6];
    for (var k=0;k<8;k++) { Test.assert(a.push(wrong[k])==null); }
    var conflict=M90Vectors.packets(4) as Array<ByteArray>;
    Test.assert(a.push(conflict[0])==null);
    conflict[0][8]=99;
    for (var t=0;t<conflict.size();t++) { Test.assert(a.push(conflict[t])==null); }
    var finalPackets=M90Vectors.packets(5) as Array;
    for (var n=0;n<7;n++) { Test.assert(a.push(finalPackets[n])==null); }
    Test.assert(a.push(finalPackets[7])!=null);
    var bad=M90Vectors.status() as ByteArray;
    bad[0]=4;
    Test.assert(!a.acceptStatus(bad) && a.push(next[0])==null);
    return true;
}

(:test)
function m90GapAndMap(logger) {
    var a=new FrameAssembler(), adapter=new DisplayAdapter();
    a.acceptStatus(M90Vectors.status());
    var p=M90Vectors.packets(1) as Array;
    var frame=null;
    for (var j=0;j<8;j++) { frame=a.push(p[j]); }
    var page=adapter.convert(frame,1001,null,null);
    Test.assert(page.localRider.watts==380 && page.localRider.rpm==92);
    frame.second+=3;
    var changed=adapter.convert(frame,1007,123,70) as DisplaySnapshot;
    Test.assert(changed.localRider.mean60W==123 && (changed.peers[0] as RiderDisplay).historyW[58]==null);
    Test.assert((changed.peers[0] as RiderDisplay).historyW[56]==380 && (page.localRider as RiderDisplay).historyW[59]==380);
    frame.session+=1;
    var fresh=adapter.convert(frame,null,null,null) as DisplaySnapshot;
    Test.assert((fresh.peers[0] as RiderDisplay).historyW[56]==null && fresh.localRider.watts==null);
    return true;
}
