import Toybox.Lang;

// Each sample replaces the last cell of its board second. Never fill a gap.
class M9Trace {
    var points as Array=[]; var last;
    function put(sec,w) {
        var delta=last==null ? 60 : sec-last;
        if (delta<0 || delta>=60) { points=new [60]; }
        else if (delta>0) {
            for (var i=0;i<60;i++) { points[i]=i+delta<60 ? points[i+delta] : null; }
        }
        last=sec;
        points[59]=w;
        return points.slice(0,60);
    }
    function mean() {
        var sum=0, n=0;
        for (var i=0;i<60;i++) {
            if (points[i]!=null) { sum+=points[i]; n++; }
        }
        return n==0 ? null : (sum+n/2)/n;
    }
}

class DisplayAdapter {
    var sid, meter, local, avg; var traces as Dictionary={};
    function reset() {
        sid=null;
        traces={};
        local=new M9Trace();
        avg=new M9Trace();
    }

    function convert(frame as BoardSnapshot,number,watts,cadence) {
        if (sid!=frame.session) { reset(); sid=frame.session; }
        if (meter!=number) { local=new M9Trace(); meter=number; }
        var sec=frame.second, healthy=(frame.flags&1)!=0;
        var g=frame.group;
        var aw=healthy ? m9Value(m9Word(g,6),65535) : null;
        var group=new RiderDisplay("AVG",aw,healthy ? m9Value(m9Word(g,8),65535) : null,
            healthy ? m9Value(g[10],255) : null,avg.put(sec,aw));
        group.reception=healthy ? g[11] : OFFLINE;
        var peers=[], mine=null, matches=0;
        var rows=frame.rows as Array<ByteArray>;
        var keys=traces.keys();
        for (var k=0;k<keys.size();k++) {
            var age=sec-traces[keys[k]].last;
            if (age>=60 || age<0) { traces.remove(keys[k]); }
        }
        if (healthy) {
            for (var j=0;j<rows.size();j++) {
                if (frame.matches(rows[j],number)) { matches++; mine=j; }
            }
            for (var i=0;i<rows.size();i++) {
                var r=rows[i], id=m9Word(r,6), rx=(r[19]>>4)&3;
                var w=rx==OFFLINE ? null : m9Value(m9Word(r,14),65535);
                if (!traces.hasKey(id)) { traces[id]=new M9Trace(); }
                var history=traces[id].put(sec,w);
                if ((matches==1 && i==mine) || peers.size()==5) { continue; }
                var peer=new RiderDisplay("P"+id.format("%02d"),w,m9Value(m9Word(r,16),65535),
                    m9Value(r[18],255),history);
                peer.behavior=r[19]&15;
                peer.reception=rx;
                peers.add(peer);
            }
        }
        var badge=0;
        if (matches==1 && ((rows[mine][19]>>4)&3)!=OFFLINE) {
            var m=rows[mine];
            badge=m[19]&15;
            if (watts==null) { watts=m9Value(m9Word(m,14),65535); }
            if (cadence==null) { cadence=m9Value(m[18],255); }
        }
        var line=local.put(sec,watts);
        var selfRow=new RiderDisplay("ME",watts,local.mean(),cadence,line);
        selfRow.behavior=badge;
        var title=!healthy ? "OFF" : (matches>1 || number==null || number<=0 || number>=65535 ? "MAP?" : "M9 "+frame.valid+"/"+frame.tracked);
        if (healthy && frame.events>6) { title="EV "+frame.events; }
        if (healthy && g[11]==1) { title="NO SCAN"; }
        return new DisplaySnapshot(title,selfRow,group,peers);
    }
}
