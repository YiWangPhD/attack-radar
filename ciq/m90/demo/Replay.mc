import Toybox.Activity;
import Toybox.Application;
import Toybox.Graphics;
import Toybox.System;
import Toybox.Lang;
import Toybox.WatchUi;

class M90Demo extends Application.AppBase {
    function initialize() { AppBase.initialize(); }
    function getInitialView() as [Views] or [Views, InputDelegates] {
        return [new M90Field()];
    }
}

class M90Replay {
    var wire, adapter;
    function initialize() {
        wire=new FrameAssembler();
        wire.acceptStatus(M90Vectors.status());
        adapter=new DisplayAdapter();
    }
    function page(index) {
        var packets=M90Vectors.packets(index) as Array;
        for (var i=0;i<packets.size();i++) {
            var frame=wire.push(packets[i]);
            if (frame!=null) { return adapter.convert(frame,1001,240+10*index,91); }
        }
        return null;
    }
}

// Slow the recorded half-second snapshots down for visual inspection.
class M90Field extends WatchUi.DataField {
    var table, replay, startMs, current, step=-1;
    function initialize() {
        DataField.initialize();
        table=new RadarTable();
    }
    function compute(info as Activity.Info) as Void {}
    function onUpdate(dc as Graphics.Dc) as Void {
        var now=System.getTimer();
        if (startMs==null) { startMs=now; }
        var next=(((now-startMs)&0x7fffffff)/5000)%M90Vectors.COUNT;
        if (next!=step) {
            if (next<step || step<0) { replay=new M90Replay(); step=-1; }
            while (step<next) { step++; current=replay.page(step); }
            System.println("M90 "+step+" "+current.heading+" peers="+current.peers.size());
        }
        table.paint(dc,current);
    }
}
