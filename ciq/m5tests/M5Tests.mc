import Toybox.Test;
import Toybox.Lang;
import Toybox.Graphics;
import Toybox.Activity;
import Toybox.System;

function m5Status(mode) as ByteArray {
    return [1,mode,1,3,82,65,42,0,0,2,7,0]b;
}

function feedM5(l,packets as Array<ByteArray>,now) {
    for (var i=packets.size()-1;i>=0;i--) { l.receivePacket(packets[i],now); }
}

(:test)
function m5Modes(logger) {
    var l=new Link(), f=l.frames;
    Test.assert(f.modeText().equals("--"));
    Test.assert(l.verifyStatus(m5Status(1)) && f.modeText().equals("DEMO"));
    feedM5(l,m5seq9(),1000);
    Test.assert(f.usable(1000) && f.last==9);
    Test.assert(l.verifyStatus(m5Status(1)) && f.validNow);
    Test.assert(!l.verifyStatus(m5Status(0)) && f.sid==null && !f.validNow);
    Test.assert(!l.verifyStatus(m5Status(2)));
    var wrong=m5Status(0); wrong[2]=0;
    Test.assert(!l.verifyStatus(wrong));
    Test.assert(l.verifyStatus(m5Status(0)) && f.modeText().equals("LIVE"));
    var scope=m5Status(0); scope[8]=1;
    Test.assert(!l.verifyStatus(scope) && f.mode==null);
    return true;
}

(:test)
function m5Firmware(logger) {
    var l=new Link(), f=l.frames;
    Test.assert(l.verifyStatus(m5Status(0)));
    feedM5(l,m5seq8(),1000);
    Test.assert(f.usable(1000) && (f.latest.body as ByteArray)[7]==0);
    feedM5(l,m5seq9(),2000);
    var b=f.latest.body as ByteArray;
    Test.assert(b[7]==2 && b[8]==1 && b[9]==2 && (b[43]&8)!=0 && u16(b,44)==0);
    feedM5(l,m5seq10(),3000);
    Test.assert((f.latest.body as ByteArray)[52]==8);
    feedM5(l,m5seq11(),5000);
    Test.assert((f.latest.body as ByteArray)[7]==1 && (f.latest.body as ByteArray)[8]==1 && (f.latest.body as ByteArray)[9]==0);
    feedM5(l,m5seq12(),6000);
    Test.assert((f.latest.body as ByteArray)[52]==6);
    feedM5(l,m5seq13(),7000);
    Test.assert(!f.usable(7000) && f.mapped==null);
    feedM5(l,m5seq14(),8000);
    Test.assert(!f.usable(8000));
    feedM5(l,m5seq15(),9000);
    Test.assert(!f.usable(9000) && f.complete==8 && f.gaps==0 && f.bad==0);
    return true;
}

(:test)
function m5ExpiryAndRestart(logger) {
    var l=new Link(), f=l.frames, r=new Rider();
    Test.assert(l.verifyStatus(m5Status(1)));
    r.update(1000,3,5.0,123,210,85,null);
    l.history.add(r,f);
    feedM5(l,m5seq9(),1000);
    Test.assert(l.history.matched!=null && f.usable(3999));
    l.poll(4000);
    Test.assert(!f.usable(4000) && f.expired && l.history.matched==null);
    r.update(4000,3,6.0,124,212,86,null);
    l.history.add(r,f);
    var row=(l.history.rows as Array)[1] as Array;
    Test.assert(row[5]==null && row[6]==212 && row[9]==null);
    feedM5(l,m5seq10(),4020);
    Test.assert(f.usable(4020) && f.alignment==-20);
    var st=m5Status(0); st[6]=43;
    Test.assert(l.verifyStatus(st) && f.last==null && l.history.matched==null);
    feedM5(l,m5seq11(),4500);
    Test.assert(!f.validNow);
    var packets=m5seq9() as Array<ByteArray>;
    for (var i=0;i<5;i++) { packets[i][0]=43; }
    feedM5(l,packets,4600);
    Test.assert(f.usable(4600) && f.last==9 && f.modeText().equals("LIVE"));
    return true;
}

(:test)
function m5Paint(logger) {
    var canvas=Graphics.createBufferedBitmap({:width=>246,:height=>322}).get();
    var l=new Link(), field=new BridgeField(l);
    for (var i=0;i<2;i++) {
        l.frames.reset();
        Test.assert(l.verifyStatus(m5Status(i)));
        field.compute(Activity.getActivityInfo());
        feedM5(l,m5seq9(),System.getTimer());
        field.onUpdate(canvas.getDc());
        feedM5(l,m5seq13(),System.getTimer());
        field.onUpdate(canvas.getDc());
    }
    return true;
}


(:test)
function m5Cells(logger) {
    var field=new BridgeField(new Link());
    var b=[2,44,0,0,0,214,13,13]b;
    var cells=field.sourceCells(b,0);
    Test.assert(cells[0].equals("P02") && cells[1].equals("0") && cells[2].equals("--"));
    Test.assert(cells[3].equals("-42") && cells.size()==4);
    Test.assert(!field.oldRow(b,0,699) && field.oldRow(b,0,700));
    return true;
}

(:test)
function m5FullTable(logger) {
    var canvas=Graphics.createBufferedBitmap({:width=>246,:height=>322}).get();
    var l=new Link(), field=new BridgeField(l);
    field.compute(Activity.getActivityInfo());
    var f=l.frames, b=f.latest.body as ByteArray;
    f.validNow=true; f.arrival=100;
    b[6]=20; b[7]=20;
    for (var j=0;j<20;j++) {
        b[14+28*j]=j+1;
        b[15+28*j]=60;
        b[16+28*j]=254; b[17+28*j]=255;
        b[18+28*j]=254; b[19+28*j]=128; b[20+28*j]=254;
    }
    var shown=field.dashboard(canvas.getDc(),f,100,"On");
    Test.assert(shown==4 && b[6]==20 && b[546]==20);
    Test.assert(field.dashboard(canvas.getDc(),f,3100,"Stale")==0);
    return true;
}


(:test)
function groupSnapshot(logger) {
    var field=new BridgeField(new Link());
    var b=new [126]b;
    b[15]=13; b[16]=0;
    b[43]=30; b[44]=152; b[46]=73;
    b[71]=26; b[72]=240;
    b[99]=30; b[100]=156; b[102]=74;
    var row=field.groupCells(b,4);
    Test.assert(row[1].equals("103") && row[2].equals("74") && row[3].equals(""));
    Test.assert(field.groupCells(b,0)[1].equals("--"));
    b[49]=20;
    Test.assert(field.oldRow(b,42,0));
    return true;
}


(:test)
function demoFour(logger) {
    var field=new BridgeField(new Link());
    var raw=new [70]b;
    raw[14]=1; raw[42]=2;
    var rows=field.preview(raw,55);
    Test.assert(rows[70]==3 && rows[98]==4 && raw.size()==70);
    Test.assert(field.behaviorBadge(0).equals(field.behaviorBadge(0)));
    for (var i=0;i<=4;i++) {
        var badge=field.behaviorBadge(i);
        Test.assert(badge.getWidth()==56 && badge.getHeight()==43);
        for (var j=i+1;j<=4;j++) {
            Test.assert(!field.behaviorBadge(i).equals(field.behaviorBadge(j)));
        }
    }
    return true;
}

(:test)
function effortChanges(logger) {
    var f=new Frames(), b=f.latest.body as ByteArray;
    b[6]=2; b[7]=2; b[14]=1; b[15]=29;
    b[42]=2; b[43]=30; b[44]=80; b[46]=75;
    b[62]=1; b[63]=1;
    f.trackEffort(b,false);
    Test.assert(f.efforts[0].badge<0 && f.efforts[1]==null);
    b[62]=0; f.trackEffort(b,true);
    Test.assert(f.efforts[0].badge<0);
    b[62]=1; f.trackEffort(b,true);
    Test.assert(f.efforts[0].badge==2);
    b[44]=64; b[45]=1;
    f.trackEffort(b,true); f.trackEffort(b,true);
    Test.assert(f.efforts[0].badge==4);
    f.trackEffort(b,true); f.trackEffort(b,true);
    Test.assert(f.efforts[0].badge==0);
    b[49]=20; f.trackEffort(b,true);
    Test.assert(f.efforts[0].badge<0);
    b[49]=0; b[44]=0; b[45]=0;
    f.trackEffort(b,true); f.trackEffort(b,true);
    Test.assert(f.efforts[0].badge<0);
    b[44]=80; f.trackEffort(b,true); b[42]=3; f.trackEffort(b,true);
    Test.assert(f.efforts[0].badge<0);
    f.trackEffort(b,false);
    Test.assert(f.efforts[0].badge<0);
    f.mode=0; f.arrival=100; f.validNow=true;
    var canvas=Graphics.createBufferedBitmap({:width=>246,:height=>322}).get();
    var field=new BridgeField(new Link());
    field.compute(Activity.getActivityInfo());
    f.trackEffort(b,true);
    Test.assert(field.dashboard(canvas.getDc(),f,100,"On")==1);
    f.reset();
    Test.assert(f.efforts[0]==null);
    return true;
}
