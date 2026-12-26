import Toybox.Lang;

function u16(b as ByteArray,i) { return b[i] | (b[i+1]<<8); }
function word32(b,i) { return u16(b,i) | (u16(b,i+2)<<16); }
function forward(a,b) { var d=(a-b)&65535; return d>0 && d<32768; }

class Parts {
    var seq=null, total=0, count=0;
    var body as ByteArray=new [574]b;
    var seen as ByteArray=new [41]b;

    function start(s,t) {
        seq=s; total=t; count=0;
        for (var i=0; i<41; i++) { seen[i]=0; }
    }

    function add(p as ByteArray) {
        var i=p[4];
        if (total!=p[5] || total>41 || i>=total) { return false; }
        var offset=14*i;
        if (seen[i]!=0) {
            for (var j=0; j<14; j++) {
                if (body[offset+j]!=p[6+j]) { return false; }
            }
        } else {
            for (var k=0; k<14; k++) { body[offset+k]=p[6+k]; }
            seen[i]=1; count++;
        }
        return true;
    }

    // Validate the complete frame before exposing even its counts.
    function valid(caps,version) {
        var b=body as ByteArray;
        var flags=b[1];
        if (b[0]!=version || flags>7 || 2*b[6]+(version==4 ? 1+(15+8*b[6])/14 : version)!=total || u16(b,12)==0 ||
            (u16(b,10)&0xff3f)!=0 || ((b[10]&128)!=0 && (flags&2)==0) ||
            ((flags&1)!=0 && (caps&1)==0)) { return false; }
        if (version>=2) {
            var pos=14+28*b[6];
            if (b[pos]!=1 || b[pos+1]!=b[6]) { return false; }
            var limit=version==4 ? 14 : (version==3 ? 4 : 2);
            if (b[6]>limit) { return false; }
            for (var pad=pos+2+(version==4 ? 8 : 6)*b[6];pad<14*total;pad++) {
                if (b[pad]!=0) { return false; }
            }
            for (var j=0;j<b[6];j++) {
                var off=pos+2+6*j;
                if (b[off]!=11 || b[off+1]==0 || b[14+28*j]>limit) { return false; }
                for (var prior=0;prior<j;prior++) {
                    if (word32(b,pos+4+6*prior)==word32(b,off+2)) { return false; }
                }
            }
        }
        var prev=0, vis=0, peers=0, watts=0, own=0;
        var known=(caps&4)!=0;
        for (var i=14; i<14+28*b[6]; i+=28) {
            var f=b[i+1], role=f&3;
            var rx=b[i+23], samples=b[i+24];
            var w=u16(b,i+2), rpm=b[i+4];
            if (b[i]<=prev || b[i]==255 || f>63 || role==3 ||
                b[i+6]==255 || b[i+11]!=0 || b[i+27]>3 ||
                ((b[i+27]&1)==0 && b[i+26]!=0) ||
                (((b[i+27]&2)!=0)!=(b[i+8]!=255)) ||
                ((b[i+10]&128)!=0 && (flags&2)==0) ||
                ((caps&2)==0 && (b[i+9]!=255 || b[i+22]!=0)) ||
                ((f&4)!=0)==((b[i+10]&32)!=0) ||
                ((f&4)==0 && (f&56)!=0) ||
                ((f&8)==0 ? w!=0 : (w==65535 || b[i+7]==255)) ||
                ((f&16)==0 ? rpm!=0 : (rpm==255 || b[i+8]==255)) ||
                ((f&32)==0 ? b[i+5]!=0 : b[i+9]==255)) { return false; }
            var sum=word32(b,i+12), signal=u16(b,i+18);
            if (signal>=32768) { signal-=65536; }
            if (samples>rx || b[i+20]>samples || b[i+21]>samples || b[i+22]>rx ||
                sum<0 || sum>65534*b[i+20] || u16(b,i+16)>254*b[i+21] ||
                signal < -128*b[i+22] || signal>127*b[i+22]) { return false; }
            prev=b[i];
            if (role==1) { own++; }
            if ((f&4)!=0) {
                vis++;
                if (role==0) { known=false; }
                if (role==2) { peers++; }
                if ((f&8)!=0) { watts++; }
            }
        }
        if (own>((caps&4)!=0 ? 1 : 0)) { return false; }
        if (flags!=1 || (b[10]&64)!=0) { vis=255; peers=255; watts=255; }
        return b[7]==vis && b[8]==(known ? peers : 255) && b[9]==watts;
    }
}

// Four recent power samples only. Row changes restart the window.
class EffortWindow {
    var source=0, a=0, b=0, c=0, d=0, count=0, badge=-1;
    function observe(buf as ByteArray,i) {
        if (source!=buf[i]) { count=0; badge=-1; source=buf[i]; }
        if ((buf[i+1]&28)!=28 || buf[i+6]>=20 || buf[i+7]>=20 ||
            buf[i+8]>=20 || buf[i+4]==0 || u16(buf,i+2)==0 || (buf[i+10]&128)!=0) {
            count=0; badge=-1; return;
        }
        // A held reading may remain visible, but cannot confirm a change.
        if (buf[i+20]==0 || buf[i+21]==0) { return; }
        sample(u16(buf,i+2));
    }
    function sample(watts) {
        a=b; b=c; c=d; d=watts;
        if (count<4) { count++; }
        badge=-1;
        if (count<2) { return; }
        var floor=c<d ? c : d;
        if (count==4 && floor>=180 && floor*2>=a+b+160 && floor*4>=3*(a+b)) {
            badge=4;
        } else if (floor>=300) { badge=0; }
        else if (c<=100 && d<=100) { badge=2; }
    }
}

class Frames {
    var efforts as Array = new [14];
    function trackEffort(buf as ByteArray,continuous) {
        var n=0;
        if (continuous==false || buf[7]==255) { efforts=new [14]; }
        if (buf[7]==255) { return; }
        for (var k=0;k<buf[6] && n<efforts.size();k++) {
            var i=14+28*k;
            if (version<2 && (buf[i+1]&3)==1) { continue; }
            if (efforts[n]==null) { efforts[n]=new EffortWindow(); }
            efforts[n].observe(buf,i);
            n++;
        }
        for (;n<efforts.size();n++) { efforts[n]=null; }
    }
    var version=0, sid=null, capacity=0, caps=0, mode=null, scope=null;
    var first=new Parts(), second=new Parts(), latest=new Parts();
    var high=null, last=null, arrival=null, board=null, mapped=null;
    var complete=0, gaps=0, bad=0, residual=null, offset=null, alignment=null;
    var validNow=false, expired=false, pendingSince=null;
    var rebases=0, lastError="";

    function clearClock() {
        mapped=null; alignment=null; residual=null; offset=null;
    }
    function reset() {
        efforts=new [14];
        mode=null; scope=null; capacity=0; caps=0;
        version=0; sid=null; last=null; high=null; arrival=null; board=null;
        first.seq=null; second.seq=null; latest.seq=null;
        pendingSince=null; validNow=false; expired=false; clearClock();
    }
    function acceptStatus(p as ByteArray?,boardId) {
        if (p==null || p.size()!=12 || (p[0]!=1 && !(IS_M63 && p[1]==0 && p[8]==0 && p[10]==7 &&
            ((p[0]==2 && p[9]==2) || (p[0]==3 && p[9]==4) || (p[0]==4 && p[9]==14)))) ||
            p[1]>1 || (!IS_M5 && p[1]!=1) ||
            word32(p,2)!=boardId || u16(p,6)==0 || p[8]>1 ||
            p[9]<1 || p[9]>20 || p[10]>7 || p[11]!=0) { reset(); return false; }
        if (sid!=u16(p,6)) { reset(); }
        else if (version!=p[0] || mode!=p[1] || scope!=p[8] || capacity!=p[9] || caps!=p[10]) { reset(); return false; }
        version=p[0]; mode=p[1]; scope=p[8];
        sid=u16(p,6); capacity=p[9]; caps=p[10];
        return true;
    }
    // Never cache an identity separately from its complete snapshot.
    function mapReady(now) {
        // latest contains both rows and tags. In-flight fragments only touch first/second.
        return version>=2 && usable(now);
    }
    function sourceFor(number,now) {
        if (!mapReady(now) || number==null || number<=0 || number>=65535) { return null; }
        var buf=latest.body as ByteArray;
        var found=0;
        for (var j=0;j<buf[6];j++) {
            var row=14+28*j, pos=16+28*buf[6]+6*j;
            var h=0x811c9dc5;
            var fields=[sid&255,sid>>8,buf[pos],buf[pos+1],number&255,number>>8];
            for (var k=0;k<6;k++) { h=(h^fields[k])*16777619; }
            if (h!=word32(buf,pos+2)) { continue; }
            if (found!=0 || buf[row+6]*100+(now-arrival)>=3000 || (buf[row+1]&4)==0 || (buf[row+10]&64)!=0) { return null; }
            found=buf[row];
        }
        return found==0 ? null : found;
    }
    function modeText() {
        if (mode==null) { return "--"; }
        return mode==0 ? "LIVE" : "DEMO";
    }
    function usable(now) {
        // Painting can precede tick(). Expire rows and their tags together.
        if (version>=2 && pendingSince!=null && now-pendingSince>=1000) { return false; }
        return validNow && arrival!=null && now-arrival>=0 && now-arrival<3000 &&
            (latest.body as ByteArray)[7]!=255;
    }
    function tick(now) {
        if (pendingSince!=null && now-pendingSince>=1000) { validNow=false; }
        if (!expired && arrival!=null && (now-arrival>=3000 || now-arrival<0)) {
            validNow=false; expired=true; clearClock();
            first.total=0; second.total=0;
        }
    }
    function push(p as ByteArray,now) {
        tick(now);
        if (p.size()!=20) { bad++; lastError="L"; return false; }
        if (sid==null || u16(p,0)!=sid) { return false; }
        var s=u16(p,2);
        if (last!=null && !forward(s,last)) { return false; }
        if (high==null || forward(s,high)) {
            if (high!=null && high!=last && first.seq==high) { validNow=false; }
            var swap=second; second=first; first=swap;
            first.start(s,p[5]); high=s;
            if (pendingSince==null) { pendingSince=now; }
        }
        if (((high-s)&65535)>1) { return false; }
        var part=(s==high ? first : second) as Parts;
        if (part.seq!=s) { part.start(s,p[5]); }
        if (part.total==0) { bad++; lastError="X"; validNow=false; return false; }
        if ((version==4 ? (part.total<2 || part.total>38) :
            (part.total<version || part.total%2!=version%2 || part.total>version+2*capacity)) || !part.add(p)) {
            part.total=0; bad++; lastError="F"; validNow=false; return false;
        }
        if (part.count!=part.total) { return false; }
        if (!part.valid(caps,version)) {
            part.total=0; bad++; lastError="V"; validNow=false; return false;
        }
        if (last!=null) { gaps+=((s-last-1)&65535); }
        else if (second.seq!=null && ((s-second.seq)&65535)==1) { gaps++; }
        if (s==high) { first=latest; pendingSince=null; } else { second=latest; }
        latest=part;
        var ms=word32(part.body,2);
        // A succession of small timing changes can defeat the adjacent-frame check.
        // Preserve the triggering residual, but don't pair the suspect frame.
        var skew=mapped==null ? null : now-(ms+offset);
        if ((part.body as ByteArray)[7]==255) { clearClock(); }
        else if (skew!=null && (ms-board<=0 || ((now-arrival)-(ms-board)).abs()>2000 ||
                 skew.abs()>1000)) {
            clearClock(); residual=skew; rebases++;
        }
        else {
            if (mapped==null) { offset=now-ms; }
            mapped=ms+offset; residual=now-mapped;
        }
        if (IS_M5 && mode==0) {
            trackEffort(part.body,validNow && last!=null && ((s-last)&65535)==1 &&
                        now-arrival>=0 && now-arrival<2000 && ms-board>0 && ms-board<2000);
        }
        last=s; board=ms; arrival=now; complete++;
        expired=false; validNow=true; alignment=null;
        return true;
    }
}
