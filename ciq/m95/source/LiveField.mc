import Toybox.Application;
import Toybox.AntPlus;
import Toybox.Activity;
import Toybox.Graphics;
import Toybox.Lang;
import Toybox.System;
import Toybox.WatchUi;

class RadarLive extends Application.AppBase {
    var link;
    function initialize() { AppBase.initialize(); }
    function getInitialView() as [Views] or [Views, InputDelegates] {
        link=new Link();
        var field=new LiveField(link);
        field.attachMeter();
        link.begin();
        return [field,new LiveTap(field)];
    }
    function onStop(state) as Void { if (link!=null) { link.stop(); } }
}

class LiveTap extends WatchUi.InputDelegate {
    var field;
    function initialize(view) { InputDelegate.initialize(); field=view; }
    function onTap(evt as WatchUi.ClickEvent) as Boolean {
        return field.tapReceiver(evt.getCoordinates()[1],System.getTimer());
    }
}

class LiveField extends WatchUi.DataField {
    var link, powerMeter;
    var table=new RadarTable();
    var painted as Array?=null, pageStart=0, tapHeight=0, allowSwitch=false;
    const INK=0x0B1B2B;
    const MINT=0x66F2CE;
    const WHITE=0xFFFFFF;

    function initialize(l) { DataField.initialize(); link=l; }
    function attachMeter() {
        try { powerMeter=new AntPlus.BikePower(null); }
        catch (e) { powerMeter=null; }
    }
    function compute(info as Activity.Info) as Void {
        var now=System.getTimer(), number=null;
        if (powerMeter!=null) {
            try {
                var state=powerMeter.getDeviceState();
                if (state!=null && state.state==AntPlus.DEVICE_STATE_TRACKING) {
                    number=state.deviceNumber;
                }
            } catch (e) { number=null; }
        }
        link.history.sample(now,number,info.currentPower,info.currentCadence);
        link.poll(now);
    }
    function onTimerReset() as Void {
        link.history=new LiveDisplay();
        link.frames.adapter.reset();
    }

    function tapReceiver(y,now) {
        if (!link.phase.equals("Scan") || tapHeight<=0) { return false; }
        var list=link.receivers;
        if (list.manual && painted!=null) {
            var pos=y*6/tapHeight-1;
            if (pos>=0 && pos<painted.size()) { link.choose(painted[pos],now); }
            else if (pos==4) { pageStart+=4; }
            painted=null;
            return true;
        }
        if (allowSwitch && y>=tapHeight-tapHeight/10) {
            list.manual=true;
            allowSwitch=false;
            return true;
        }
        return false;
    }

    function label(dc,x,y,w,h,t,color) {
        table.text(dc,x,w,y,h,t,color,3);
    }
    function drawReceivers(dc,now) {
        var list=link.receivers;
        list.expire(now);
        var w=dc.getWidth(), h=tapHeight/6;
        if (pageStart>=list.rows.size()) { pageStart=0; }
        painted=[];
        label(dc,0,h/2,w,h,"Select Radar",MINT);
        for (var i=pageStart;i<list.rows.size() && i<pageStart+4;i++) {
            var row=(list.rows as Array)[i] as Array;
            var y=(i-pageStart+1)*h;
            dc.setColor(i%2==0 ? 0x1C364A : 0x102636,INK);
            dc.fillRectangle(0,y,w,h-1);
            label(dc,0,y+h/2,w,h,row[0]+"   "+row[2].toString()+" dBm",WHITE);
            painted.add(row[0]);
        }
        label(dc,0,5*h+h/2,w,h,list.rows.size()>4 ? "Next >" : "Scanning...",MINT);
    }
    function drawLive(dc,now) {
        tapHeight=dc.getHeight();
        allowSwitch=false;
        painted=null;
        if (link.phase.equals("Stream") && link.frames.fresh(now) && link.history.matched!=null) {
            table.paint(dc,link.history.matched);
            return;
        }
        dc.setColor(WHITE,INK);
        dc.clear();
        if (link.phase.equals("Scan")) {
            if (link.receivers.manual) { drawReceivers(dc,now); return; }
            allowSwitch=link.receivers.saved!=null && link.offlineSince!=null && now-link.offlineSince>=30000;
        }
        var w=dc.getWidth(), h=tapHeight/10;
        var title=link.phase;
        if (title.equals("Stream")) { title=link.frames.arrival==null ? "Waiting" : "Stale"; }
        if (title.equals("Wrong")) { title="Requires BLE v5"; }
        var name=link.phase.equals("Scan") ? link.receivers.saved : link.receivers.selected;
        label(dc,0,3*h,w,h,"ATTACK RADAR",MINT);
        label(dc,0,5*h,w,h,title,WHITE);
        if (name!=null) { label(dc,0,7*h,w,h,name,WHITE); }
        if (allowSwitch) { label(dc,0,tapHeight-h/2,w,h,"Tap: select Radar",MINT); }
    }
    function onUpdate(dc as Graphics.Dc) as Void {
        var now=System.getTimer();
        link.poll(now);
        drawLive(dc,now);
    }
}
