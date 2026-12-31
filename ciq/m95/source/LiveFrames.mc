import Toybox.Lang;

// The same Link delegate is used by the v4 bridge and the v5 live field.
// Only the selected build supplies configureReceiver().
const IS_M5=true;
const DEMO=false;
const RADAR_NAME="*";

function configureReceiver(link) {
    link.receiverVersion=5;
    link.frames=new LiveFrames();
    link.history=new LiveDisplay();
}

class LiveFrames {
    var wire=new FrameAssembler();
    var sid, version, arrival, latest, partialSince;
    var validNow=false;
    var adapter=new DisplayAdapter();

    function reset() {
        wire.reset();
        adapter.reset();
        sid=null;
        version=null;
        arrival=null;
        partialSince=null;
        latest=null;
        validNow=false;
    }

    function acceptStatus(value as ByteArray?,target) {
        if (value==null || value.size()!=12 || m9Wide(value,2)!=target || !wire.acceptStatus(value)) {
            reset();
            return false;
        }
        if (sid!=wire.sid) {
            adapter.reset();
            arrival=null;
            partialSince=null;
            latest=null;
            validNow=false;
        }
        sid=wire.sid;
        version=5;
        return true;
    }

    function fresh(now) {
        return validNow && arrival!=null && now-arrival>=0 && now-arrival<3000;
    }

    // An unhealthy frame still proves the link is alive but cannot commit a board preference.
    function usable(now) {
        return fresh(now) && (latest.flags&1)!=0;
    }

    function tick(now) {
        // Retire the sequence too: a late final fragment must not revive stale data.
        if (partialSince!=null && (now<partialSince || now-partialSince>=3000)) {
            wire.parts=null;
            partialSince=null;
        }
        if (validNow && !fresh(now)) {
            validNow=false;
            latest=null;
            adapter.reset();
            // Keep arrival for Link's eight-second recovery timer.
        }
    }

    function push(value as ByteArray,now) {
        tick(now);
        var before=wire.serial;
        var frame=wire.push(value);
        if (wire.parts==null) { partialSince=null; }
        else if (wire.serial!=before) { partialSince=now; }
        if (frame==null) { return false; }
        latest=frame;
        arrival=now;
        validNow=true;
        return true;
    }
}

class LiveDisplay {
    var matched, sampleTime, number, watts, rpm;
    function sample(now,id,power,cadence) {
        sampleTime=now;
        number=id;
        watts=power;
        rpm=cadence;
    }
    function match(f as LiveFrames) {
        var ok=sampleTime!=null && f.arrival>=sampleTime && f.arrival-sampleTime<3000;
        matched=f.adapter.convert(f.latest,ok ? number : null,ok ? watts : null,ok ? rpm : null);
    }
}
