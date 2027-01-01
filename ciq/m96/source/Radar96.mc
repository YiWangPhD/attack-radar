import Toybox.Application;
import Toybox.WatchUi;

class Radar96 extends RadarLive {
    function initialize() { RadarLive.initialize(); }
    function getInitialView() as [Views] or [Views, InputDelegates] {
        link=new Link();
        var field=new Dashboard96(link);
        field.attachMeter();
        link.begin();
        return [field,new LiveTap(field)];
    }
}

class Dashboard96 extends LiveField {
    function initialize(l) { LiveField.initialize(l); }

    // The transport owns the immutable snapshot. Only the header is screen-specific.
    function drawLive(dc,now) {
        if (!link.phase.equals("Stream") && !link.phase.equals("Reconnect")) {
            LiveField.drawLive(dc,now);
            return;
        }
        tapHeight=dc.getHeight();
        painted=null;
        allowSwitch=false;
        var f=link.frames;
        var s=link.history.matched;
        if (link.phase.equals("Stream") && f.fresh(now) && s!=null) {
            var b=f.latest;
            table.connected=(b.flags&1)!=0;
            var title=b.valid+" LIVE";
            if (!table.connected) { title="OFF"; }
            else if (s.heading.equals("NO SCAN")) { title="NO SCAN"; }
            else if (b.events>6) { title=b.events+" EVENTS"; }
            else if (s.heading.equals("MAP?")) { title="MAP?"; }
            table.paint(dc,new DisplaySnapshot(title,s.localRider,s.average,s.peers));
            return;
        }

        // Drop every board value on expiry, even when onUpdate runs before compute.
        table.connected=false;
        var titleOff=link.phase.equals("Reconnect") ? "RELINK" : (f.arrival==null ? "WAIT" : "STALE");
        var h=link.history;
        var fresh=h.sampleTime!=null && now>=h.sampleTime && now-h.sampleTime<3000;
        var myself=new RiderDisplay("ME",fresh ? h.watts : null,null,fresh ? h.rpm : null,new [60]);
        myself.historyW[59]=myself.watts;
        var group=new RiderDisplay("AVG",null,null,null,new [60]);
        group.reception=OFFLINE;
        table.paint(dc,new DisplaySnapshot(titleOff,myself,group,[]));
    }
}
