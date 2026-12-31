import Toybox.Application;
import Toybox.Activity;
import Toybox.WatchUi;
import Toybox.Graphics;
import Toybox.System;
import Toybox.Lang;

// Simulator only. Inject byte notifications at board timestamps, never open BLE.
class Preview96 extends Application.AppBase {
    function initialize() { AppBase.initialize(); }
    function getInitialView() as [Views] or [Views, InputDelegates] {
        return [new PreviewField()];
    }
}

class PreviewField extends Dashboard96 {
    var start=null, delivered=-1, previous=-1;
    function initialize() {
        Dashboard96.initialize(new Link());
        link.remember=false;
        link.receivers.selected="AR113355";
        link.verifyStatus(M90Vectors.status());
        link.setPhase("Stream");
    }
    function compute(info as Activity.Info) as Void {}
    function onUpdate(dc as Graphics.Dc) as Void {
        var now=System.getTimer();
        if (start==null) { start=now; }
        var step=(now-start)/500;
        if (step-delivered>6) { delivered=step-1; }
        while (delivered<step) {
            delivered++;
            var tick=delivered%60, t=start+delivered*500;
            link.history.sample(t,1001,245+tick%12,91);
            if (tick>=40 && tick<52) { continue; }
            var scene=tick<14 ? 1 : (tick<28 ? 2 : (tick<36 ? 4 : (tick<40 ? 0 : 5)));
            var packets=M90Vectors.packets(scene) as Array<ByteArray>;
            for (var i=0;i<packets.size();i++) {
                var p=packets[i];
                p[2]=delivered&255; p[3]=(delivered>>8)&255;
                if (i==0) {
                    for (var j=0;j<4;j++) {
                        p[8+j]=((delivered*500)>>(8*j))&255;
                        p[16+j]=((delivered/2)>>(8*j))&255;
                    }
                }
                link.receivePacket(p,t);
            }
        }
        link.poll(now);
        drawLive(dc,now);
        if (previous!=step/4) {
            previous=step/4;
            System.println("M96 tick="+step+" size="+dc.getWidth()+"x"+dc.getHeight()+" missing="+table.missingLabels);
        }
    }
}
