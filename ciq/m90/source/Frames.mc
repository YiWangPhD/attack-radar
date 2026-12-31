import Toybox.Lang;

function m9Word(p as ByteArray,i) { return p[i] | (p[i+1]<<8); }
function m9Wide(p as ByteArray,i) { return m9Word(p,i) | (m9Word(p,i+2)<<16); }
function m9Value(n,missing) { return n==missing ? null : n; }

class BoardSnapshot {
    var session, seq, boardMs, second, flags, tracked, valid, events;
    var group as ByteArray; var rows as Array;
    function initialize(sid,serial,parts as Array) {
        session=sid;
        seq=serial;
        var h=parts[0] as ByteArray;
        flags=h[7];
        boardMs=m9Wide(h,8);
        second=m9Wide(h,16);
        tracked=h[13];
        valid=h[14];
        events=h[15];
        group=parts[1];
        rows=parts.slice(2,parts.size());
    }

    function matches(p as ByteArray,number) {
        if (number==null || number<=0 || number>=65535) { return false; }
        var hash=0x811c9dc5;
        var fields=[session&255,session>>8,p[8],p[9],number&255,number>>8];
        for (var i=0;i<6;i++) { hash=(hash^fields[i])*16777619; }
        return hash==m9Wide(p,10);
    }
}

// One in-flight snapshot. A newer sequence retires incomplete or rejected data.
class FrameAssembler {
    var sid, serial, count; var parts as Array?;
    function reset() { sid=null; serial=null; parts=null; count=0; }

    function acceptStatus(p as ByteArray) {
        if (p.size()!=12 || p[0]!=5 || p[1]!=0 || m9Wide(p,2)!=0x41520301 ||
            m9Word(p,6)==0 || p[8]!=0 || p[9]!=14 || p[10]!=7 || p[11]!=0) {
            reset();
            return false;
        }
        if (sid!=m9Word(p,6)) { reset(); sid=m9Word(p,6); }
        return true;
    }

    function push(p as ByteArray) {
        if (sid==null || p.size()!=20 || m9Word(p,0)!=sid) { return null; }
        var s=m9Word(p,2), i=p[4], total=p[5];
        if (total<2 || total>8 || i>=total) { return null; }
        if (serial!=s) {
            if (serial!=null && ((s-serial)&65535)>=32768) { return null; }
            serial=s;
            parts=new [total];
            count=0;
        }
        if (parts==null) { return null; }
        if (parts.size()!=total) { parts=null; return null; }
        var prior=parts[i] as ByteArray?; if (prior!=null) {
            for (var j=6;j<20;j++) {
                if (prior[j]!=p[j]) { parts=null; break; }
            }
            return null;
        }
        parts[i]=p.slice(0,20);
        count++;
        if (count!=total) { return null; }
        var full=parts;
        parts=null;
        if (!validFrame(full)) { return null; }
        return new BoardSnapshot(sid,s,full);
    }

    function validFrame(blocks as Array) {
        var h=blocks[0] as ByteArray, g=blocks[1] as ByteArray, n=h[12];
        if (h[6]!=5 || h[7]>3 || n+2!=blocks.size() || h[13]>14 ||
            h[14]>h[13] || n>h[13] || h[15]>h[13] ||
            ((h[7]&2)!=0)!=(h[15]>6) || g[11]>2) { return false; }
        for (var k=12;k<20;k++) { if (g[k]!=0) { return false; } }
        var seen={};
        var active=0;
        for (var i=2;i<blocks.size();i++) {
            var r=blocks[i] as ByteArray, id=m9Word(r,6), bits=r[19], code=bits&15;
            if (id==0 || seen.hasKey(id) || bits>=128 || (bits&48)==48 ||
                code>12 || ((bits&64)!=0 && (code<4 || code>8))) { return false; }
            seen[id]=true;
            if (code>=4 && code<=8) { active++; }
        }
        return active==(h[15]>6 ? 6 : h[15]);
    }
}
