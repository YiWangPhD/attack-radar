import Toybox.Test;
import Toybox.Lang;
import Toybox.Graphics;
import Toybox.System;
import Toybox.Activity;

function fixtureFrames() {
    var f=new Frames();
    Test.assert(f.acceptStatus(vecstatus(),0x01020304));
    return f;
}

(:test)
function wireVectors(logger) {
    var f=fixtureFrames();
    var pair=vecpair();
    for (var i=4; i>=0; i--) {
        Test.assert(f.push(pair[i],81015)==(i==0));
        Test.assert(!f.push(pair[i],81015));
    }
    var b=f.latest.body as ByteArray;
    Test.assert(f.complete==1 && f.bad==0 && f.board==42000 && f.offset==39015);
    Test.assert(b[7]==2 && b[8]==1 && b[9]==2 && u16(b,16)==204 && b[18]==86);
    Test.assert((b[43]&24)==8 && u16(b,44)==0 && b[47]-256==-68);
    Test.assert(!f.acceptStatus(vecstatus(),0x41520301) && !f.validNow);
    return true;
}

(:test)
function fullAndExpiry(logger) {
    var f=fixtureFrames();
    var all=vecfull();
    for (var i=40; i>=0; i--) { f.push(all[i],1000); }
    Test.assert(f.validNow && (f.latest.body as ByteArray)[7]==20 && (f.latest.body as ByteArray)[546]==20);
    var p=vecpair();
    f.push(p[0],2000);
    f.tick(3000);
    Test.assert(!f.validNow && !f.expired);
    f.tick(4000);
    Test.assert(f.expired && f.mapped==null);
    for (var j=1; j<5; j++) { Test.assert(!f.push(p[j],4100)); }
    var next=vecempty()[0]; next[2]=43;
    Test.assert(f.push(next,4200) && f.gaps==12 && (f.latest.body as ByteArray)[7]==0);
    f.reset();
    Test.assert(!f.validNow && !f.push(next,4300));
    var st=vecstatus(); st[6]=8;
    Test.assert(f.acceptStatus(st,0x01020304) && !f.push(next,4400));
    return true;
}

(:test)
function conflictsAndInterleave(logger) {
    var f=fixtureFrames();
    var p=vecpair();
    f.push(p[0],100);
    p[0][7]=0;
    f.push(p[0],101);
    for (var i=1; i<5; i++) { f.push(p[i],102); }
    Test.assert(f.complete==0 && f.bad>0);
    f=fixtureFrames();
    var a=vecpair(), b=vecpair();
    for (var j=0; j<5; j++) {
        b[j][2]=43;
        f.push(b[j],201);
        f.push(a[j],202);
    }
    Test.assert(f.complete==1 && f.last==43 && f.gaps==1);
    var q=vecempty()[0]; q[2]=44; q[13]=2;
    Test.assert(!f.push(q,301) && f.bad==1 && f.lastError.equals("V"));
    return true;
}

(:test)
function clockAndRing(logger) {
    var f=fixtureFrames();
    var p=vecempty()[0];
    p[2]=255; p[3]=255;
    p[8]=0x18; p[9]=255; p[10]=255; p[11]=255;
    Test.assert(f.push(p,1000));
    p[2]=0; p[3]=0;
    p[8]=0; p[9]=3; p[10]=0; p[11]=0;
    Test.assert(f.push(p,2020) && f.gaps==0 && f.residual==20);
    var r=new Rider(), h=new LocalHistory();
    for (var i=0; i<70; i++) {
        r.update(2050+i*1000,3,5.5,null,null,null,null);
        h.add(r,f);
        if (i==0) { Test.assert(f.alignment==50); }
    }
    Test.assert(h.cursor==6 && h.matched==null && h.rows[6][0]==8050);
    return true;
}

(:test)
function arrivalBetweenComputeAndPaint(logger) {
    var l=new Link(), r=new Rider();
    l.frames=fixtureFrames();
    r.update(1000,3,5.0,100,null,null,null);
    l.history.add(r,l.frames);
    var p=vecempty()[0];
    l.receivePacket(p,1637);
    Test.assert(l.frames.alignment==-637 && (l.history.matched as Array)[0]==1000);
    r.update(2000,3,5.0,105,null,null,null);
    l.history.add(r,l.frames);
    Test.assert(l.frames.alignment==363 && (l.history.matched as Array)[0]==2000);
    p[2]=43; p[8]=0xf8; p[9]=0xab;
    l.receivePacket(p,3637);
    Test.assert(l.frames.alignment==null && l.history.matched==null);
    return true;
}

(:test)
function accumulatedSkew(logger) {
    var f=fixtureFrames();
    var p=vecempty()[0];
    for (var i=0; i<6; i++) {
        var ms=42000+1000*i;
        p[2]=42+i; p[8]=ms&255; p[9]=(ms>>8)&255;
        Test.assert(f.push(p,10000+700*i));
        if (i==3) { Test.assert(f.residual==-900 && f.rebases==0); }
        if (i==4) { Test.assert(f.residual==-1200 && f.mapped==null && f.rebases==1); }
    }
    Test.assert(f.mapped==13500 && f.residual==0 && f.gaps==0 && f.complete==6);
    return true;
}

(:test)
function longClockRecovery(logger) {
    // Synthetic 642 s board timeline. Two dropped frames, +/- 5136 ms
    // accumulated skew, no individual timestamp jump. No real BLE required.
    for (var direction=-1; direction<=1; direction+=2) {
        var f=fixtureFrames(), p=vecempty()[0];
        var pending=false;
        for (var i=0; i<=642; i++) {
            if (i==200 || i==400) { continue; }
            var ms=1000*i;
            p[2]=i&255; p[3]=i>>8;
            p[8]=ms&255; p[9]=(ms>>8)&255; p[10]=(ms>>16)&255;
            var now=50000+ms+direction*8*i;
            Test.assert(f.push(p,now));
            if (pending) { Test.assert(f.mapped==now && f.residual==0); }
            pending=f.mapped==null;
            if (pending) { Test.assert(f.residual.abs()>1000 && f.alignment==null); }
            else { Test.assert(f.residual.abs()<=1000); }
        }
        Test.assert(!pending && f.rebases==5 && f.complete==641 && f.gaps==2 && f.bad==0);
    }
    return true;
}

(:test)
function bridgeDisplay(logger) {
    var canvas=Graphics.createBufferedBitmap({:width=>246,:height=>322}).get();
    var l=new Link(), field=new BridgeField(l);
    field.onUpdate(canvas.getDc());
    field.compute(Activity.getActivityInfo());
    l.frames=fixtureFrames();
    var all=vecfull();
    for (var i=0; i<41; i++) { l.frames.push(all[i],System.getTimer()); }
    field.onUpdate(canvas.getDc());
    field.compute(Activity.getActivityInfo());
    l.frames.reset();
    field.compute(Activity.getActivityInfo());
    field.onUpdate(canvas.getDc());
    Test.assert(field.rider.samples==3 && !l.frames.validNow);
    return true;
}
