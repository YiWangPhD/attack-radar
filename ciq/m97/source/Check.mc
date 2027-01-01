import Toybox.Lang;
import Toybox.WatchUi;

class Radar97 extends RadarLive {
    function initialize() { RadarLive.initialize(); }
    function getInitialView() as [Views] or [Views, InputDelegates] {
        link=new Link();
        var field=new CheckField(link);
        field.attachMeter();
        link.begin();
        return [field,new LiveTap(field)];
    }
}

// Keep totals across the Link delegate's reset and resubscribe attempts.
class CheckFrames extends LiveFrames {
    function initialize() { LiveFrames.initialize(); }
    var received=0, skipped=0, gapSeconds=0, lastTime=null;
    function push(value as ByteArray,now) {
        var previous=latest;
        if (!LiveFrames.push(value,now)) { return false; }
        if (lastTime!=null && now-lastTime>=3000) {
            gapSeconds=(now-lastTime+500)/1000;
        } else if (previous!=null && previous.session==latest.session) {
            var delta=(latest.seq-previous.seq)&65535;
            if (delta>1 && delta<32768) { skipped+=delta-1; }
        }
        lastTime=now;
        received++;
        return true;
    }
}

class CheckField extends Dashboard96 {
    var stats=new CheckFrames();
    function initialize(l) {
        Dashboard96.initialize(l);
        l.frames=stats;
    }
    function drawLive(dc,now) {
        Dashboard96.drawLive(dc,now);
        if (!link.phase.equals("Stream") || !stats.fresh(now) || link.history.matched==null) { return; }
        var band=table.top*54/100;
        var line="R"+stats.received+" L"+stats.skipped+" D"+(now-stats.arrival)+" G"+stats.gapSeconds;
        if (link.history.matched.heading.equals("NO SCAN")) { line="NO SCAN"; }
        table.rect(dc,0,0,table.width,band,INK);
        table.text(dc,0,table.width,band/2,band,line,(stats.latest.flags&1)!=0 ? MINT : 0xFF9955,3);
    }
}
