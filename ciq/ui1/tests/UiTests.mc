import Toybox.Test;
import Toybox.Graphics;
import Toybox.System;
import Toybox.Lang;

(:test)
function cycleBoundaries(logger) {
    for (var n=0;n<32;n++) {
        Test.assert(DemoPages.indexAt(n*5000)==n%16);
        Test.assert(DemoPages.indexAt(n*5000+4999)==n%16);
    }
    return true;
}

(:test)
function snapshotCases(logger) {
    var counts=[0,2,5,4,4,4,4,4,5,5,4,5,5,5,5,5];
    for (var i=0;i<16;i++) {
        var s=DemoPages.page(i);
        Test.assert(s.peers.size()==counts[i]);
        for (var j=0;j<s.peers.size();j++) {
            var p=s.peers[j] as RiderDisplay;
            Test.assert(!p.label.equals("ME") && p.historyW.size()==60);
            Test.assert(p.historyW[59]==p.watts);
            if (i>=4 && i<=6) { Test.assert(p.behavior==4*(i-4)+j+1); }
        }
    }
    var surge=DemoPages.page(10).peers[0] as RiderDisplay;
    Test.assert(surge.historyW[54]==null && surge.historyW[55]==325);
    var swapped=DemoPages.page(14).peers[1] as RiderDisplay;
    Test.assert(swapped.label.equals("P03") && swapped.historyW[55]==800);
    var last=DemoPages.page(15);
    Test.assert(last.peers[0].watts==0 && last.peers[1].watts==null);
    var coast=DemoPages.page(4).peers[1] as RiderDisplay;
    Test.assert(coast.watts==0 && coast.rpm==0 && coast.behavior==2);
    Test.assert(DemoPages.page(6).peers[3].rpm>=105);
    Test.assert(DemoPages.page(8).peers[3].reception==WEAK);
    Test.assert(DemoPages.page(9).peers[1].reception==OFFLINE);
    return true;
}

(:test)
function drawEveryPage(logger) {
    var cfg=System.getDeviceSettings();
    var w=cfg.screenWidth, h=cfg.screenHeight;
    var buf=Graphics.createBufferedBitmap({:width=>w,:height=>h,:colorDepth=>1}).get();
    var dc=buf.getDc();
    var table=new RadarTable();
    var peak=0;
    for (var i=0;i<16;i++) {
        var frame=DemoPages.page(i);
        table.paint(dc,frame);
        Test.assert(table.missingLabels==0);
        Test.assert(table.chart==(w==282 || w==480));
        if (i>=4 && i<=6) {
            for (var j=0;j<4;j++) {
                var img=table.badge((i-4)*4+j+1);
                Test.assert(img.getWidth()<=table.idEnd && img.getHeight()<=table.pitch);
            }
        }
        var used=System.getSystemStats().usedMemory;
        if (used>peak) { peak=used; }
    }
    var changed=DemoPages.page(7);
    changed.localRider.behavior=3;
    changed.average.behavior=4;
    changed.peers[0].reception=OFFLINE;
    changed.peers[0].behavior=5;
    table.paint(dc,changed);
    Test.assert(table.loaded[2] && !table.loaded[3] && !table.loaded[4]);
    table.paint(dc,DemoPages.page(0));
    Test.assert(table.cached[2]==null);
    System.println("UI1 "+w+"x"+h+" 16 pages, max sampled test heap "+peak);
    return true;
}
