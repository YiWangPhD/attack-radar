import Toybox.Test;
import Toybox.Lang;

function mappedLink() {
    var l=new Link();
    var status=m5Status(0);
    status[0]=2;
    Test.assert(l.verifyStatus(status));
    return l;
}

(:test)
function mapSwap(logger) {
    var l=mappedLink(), f=l.frames;
    feedM5(l,m63map8(),0);
    Test.assert(f.mapReady(0) && f.sourceFor(111,0)==null);
    feedM5(l,m63map9(),1000);
    Test.assert(f.sourceFor(111,1000)==1 && f.sourceFor(222,1000)==2);
    Test.assert(f.sourceFor(333,1000)==null && f.sourceFor(65647,1000)==null);
    var packets=m63swap10();
    l.receivePacket(packets[5],2000);
    Test.assert(f.mapReady(2000) && f.sourceFor(111,2000)==1);
    feedM5(l,packets,2000);
    Test.assert(f.sourceFor(111,2000)==2 && f.sourceFor(222,2000)==1);
    feedM5(l,m63map9(),2100);
    Test.assert(f.sourceFor(111,2100)==2 && f.sourceFor(111,5000)==null);
    return true;
}

(:test)
function mapSession(logger) {
    var l=mappedLink(), f=l.frames;
    feedM5(l,m63map9(),1000);
    var status=m5Status(0);
    status[0]=2; status[6]=43;
    Test.assert(l.verifyStatus(status));
    feedM5(l,m63map10(),2000);
    Test.assert(f.sourceFor(111,2000)==null);
    f.reset();
    Test.assert(l.verifyStatus(m5Status(0)));
    feedM5(l,m5seq9(),3000);
    Test.assert(f.usable(3000) && f.sourceFor(111,3000)==null);
    return true;
}

(:test)
function mapLoss(logger) {
    var l=mappedLink(), f=l.frames;
    var packets=m63map9();
    for (var i=0;i<5;i++) { l.receivePacket(packets[i],100); }
    Test.assert(!f.mapReady(100));
    feedM5(l,m63map10(),1100);
    Test.assert(f.sourceFor(111,1100)==1);
    feedM5(l,m63map14(),2100);
    Test.assert(f.sourceFor(111,2100)==null);
    return true;
}

(:test)
function mapConflict(logger) {
    var l=mappedLink(), packets=m63map9();
    var tail=packets[5] as ByteArray;
    for (var i=8;i<14;i++) { tail[i+6]=tail[i]; }
    feedM5(l,packets,100);
    Test.assert(!l.frames.mapReady(100) && l.frames.bad==1);
    var p=m63map10();
    l.receivePacket(p[5],200);
    tail=p[5] as ByteArray; tail[10]=0;
    feedM5(l,p,200);
    Test.assert(!l.frames.mapReady(200));
    return true;
}

(:test)
function mapDisplay(logger) {
    var l=mappedLink(), field=new BridgeField(l);
    feedM5(l,m63map9(),1000);
    Test.assert(field.mapLabel(l.frames,1000,field.currentSource(l.frames,1000)).equals("MAP No ID"));
    field.measuredAt=1000;
    field.activeNumber=222;
    Test.assert(field.mapLabel(l.frames,1000,field.currentSource(l.frames,1000)).equals("MAP P02"));
    field.activeNumber=111;
    Test.assert(field.mapLabel(l.frames,1000,field.currentSource(l.frames,1000)).equals("MAP P01"));
    field.activeNumber=999;
    Test.assert(field.mapLabel(l.frames,1000,field.currentSource(l.frames,1000)).equals("MAP ?"));
    Test.assert(field.mapLabel(l.frames,4000,field.currentSource(l.frames,4000)).equals("MAP --"));
    l.frames.reset();
    Test.assert(l.frames.sourceFor(111,1000)==null);
    return true;
}

class CaptureRadar extends BridgeField {
    var peerBg=0;
    var firstCell="", footer="";
    function fitLabel(dc,x,y,width,height,color,value) {
        if (y>300) { footer=value; }
    }
    var peer as Array<String> = [], avg as Array<String> = [];
    function initialize(l) { BridgeField.initialize(l); }
    function drawRow(dc,top,r,cells,bg,fg) {
        cells=cells as Array<String>;
        if (top==32) { firstCell=cells[0]; }
        if (cells[0].equals("AVG")) { avg=cells; }
        else if (!cells[0].equals("ME")) { peer=cells; peerBg=bg; }
    }
}

(:test)
function photoSwitch(logger) {
    var dc=Toybox.Graphics.createBufferedBitmap({:width=>246,:height=>322}).get().getDc();
    var l=mappedLink(), field=new CaptureRadar(l), f=l.frames;
    feedM5(l,m63map9(),1000);
    var b=f.latest.body as ByteArray;
    field.measuredAt=1000;
    field.activeNumber=111;
    b[16]=0; b[18]=0; b[44]=8; b[46]=122;
    Test.assert(field.dashboard(dc,f,1000,"On")==1);
    Test.assert(field.peer[0].equals("P02") && field.avg[1].equals("4") && field.avg[2].equals("61"));
    field.activeNumber=222;
    b[44]=0; b[46]=76;
    Test.assert(field.dashboard(dc,f,1000,"On")==1);
    Test.assert(field.peer[0].equals("P01") && field.peer[2].equals("0") && field.avg[2].equals("38"));
    b[16]=20; b[18]=84; b[43]=38; b[46]=0;
    Test.assert(field.dashboard(dc,f,1000,"On")==1);
    Test.assert(field.peer[0].equals("P01") && field.peer[1].equals("20") && field.peer[2].equals("84"));
    Test.assert(field.avg[1].equals("20") && field.avg[2].equals("84"));
    field.activeNumber=111;
    Test.assert(field.dashboard(dc,f,1000,"On")==1 && field.peer[0].equals("P02"));
    field.activeNumber=null;
    Test.assert(field.dashboard(dc,f,1000,"On")==2);
    return true;
}

(:test)
function fourteenMeters(logger) {
    var l=new Link(), status=m5Status(0), f=l.frames;
    status[0]=4; status[9]=14;
    Test.assert(l.verifyStatus(status));
    feedM5(l,m81seq30(),1000);
    Test.assert(f.mapReady(1000) && f.latest.body[6]==0);
    feedM5(l,m81seq44(),15000);
    Test.assert(f.mapReady(15000) && f.latest.body[6]==14);
    for (var j=1;j<=14;j++) { Test.assert(f.sourceFor(1000+j,15000)==j); }
    var field=new CaptureRadar(l);
    var dc=Toybox.Graphics.createBufferedBitmap({:width=>246,:height=>322}).get().getDc();
    field.measuredAt=15000; field.activeNumber=1014;
    Test.assert(field.dashboard(dc,f,15000,"On")==4);
    Test.assert(field.avg[1].equals("150") && field.footer.equals("MAP P14  4/13"));
    Test.assert(field.peer[0].equals("P10"));
    field.activeNumber=1001;
    Test.assert(field.dashboard(dc,f,15000,"On")==4 && field.peer[0].equals("P11"));
    // An instantaneous spike alone must not reorder the rolling averages.
    f.latest.body[44]=255; f.latest.body[45]=3;
    field.dashboard(dc,f,15000,"On");
    Test.assert(field.selected[0]==13 && field.selected[3]==10);
    f.efforts[13].badge=4;
    f.efforts[1].badge=4;
    f.efforts[2].badge=4;
    field.dashboard(dc,f,15000,"On");
    Test.assert(field.selected[0]==13 && field.selected[3]==2);
    f.efforts[2].badge=-1;
    field.dashboard(dc,f,15000,"On");
    Test.assert(field.selected[3]==1 && field.peer[1].equals("1023"));
    f.efforts[1].badge=-1;
    field.dashboard(dc,f,15000,"On");
    Test.assert(field.selected[3]==10);
    f.latest.body[14+13*28+1]=0;
    Test.assert(field.dashboard(dc,f,15000,"On")==4 && field.peer[0].equals("P10"));
    Test.assert(field.footer.equals("MAP P01  4/12"));
    return true;
}

(:test)
function fourMeterPaint(logger) {
    var l=new Link(), status=m5Status(0);
    status[0]=3; status[9]=4;
    Test.assert(l.verifyStatus(status));
    feedM5(l,m63four21(),1000);
    var canvas=Toybox.Graphics.createBufferedBitmap({:width=>246,:height=>322}).get();
    var field=new BridgeField(l);
    Test.assert(field.dashboard(canvas.getDc(),l.frames,1000,"On")==4);
    var packets=m63four22();
    packets[10][19]=1; // nonzero v3 padding
    feedM5(l,packets,2000);
    Test.assert(!l.frames.mapReady(2000));
    return true;
}

(:test)
function fourMeters(logger) {
    var l=new Link(), f=l.frames, status=m5Status(0);
    status[0]=3;
    Test.assert(!l.verifyStatus(status));
    status[9]=4;
    Test.assert(l.verifyStatus(status));
    feedM5(l,m63four20(),1000);
    Test.assert(f.mapReady(1000) && f.latest.body[6]==0);
    feedM5(l,m63four21(),2000);
    for (var n=1;n<=4;n++) { Test.assert(f.sourceFor(111*n,2000)==5-n); }
    var dc=Toybox.Graphics.createBufferedBitmap({:width=>246,:height=>322}).get().getDc();
    var field=new CaptureRadar(l);
    field.measuredAt=2000; field.activeNumber=111;
    Test.assert(field.dashboard(dc,f,2000,"On")==3 && field.footer.equals("MAP P04  3/3"));
    Test.assert(field.avg[1].equals("150") && field.avg[2].equals("81"));
    field.activeNumber=444;
    Test.assert(field.dashboard(dc,f,2000,"On")==3 && field.peer[1].equals("0"));
    field.activeNumber=null;
    Test.assert(field.dashboard(dc,f,2000,"On")==4);
    var parts=m63four22();
    l.receivePacket(parts[10],3000);
    Test.assert(f.sourceFor(111,3000)==4);
    for (var k=9;k>=0;k--) { l.receivePacket(parts[k],3000); }
    Test.assert(f.last==22);
    feedM5(l,m63four23(),4000);
    feedM5(l,m63four24(),5000);
    Test.assert(f.sourceFor(222,5000)==null && f.sourceFor(111,5000)==4);
    feedM5(l,m63four25(),6000);
    Test.assert(f.sourceFor(222,6000)==3);
    return true;
}

(:test)
function rxOnlyWarning(logger) {
    var dc=Toybox.Graphics.createBufferedBitmap({:width=>246,:height=>322}).get().getDc();
    var l=mappedLink(), field=new CaptureRadar(l), f=l.frames;
    feedM5(l,m63map9(),1000);
    var b=f.latest.body as ByteArray;
    field.measuredAt=1000; field.activeNumber=111;
    b[44]=0; b[45]=0; b[46]=96;
    b[48]=2; b[49]=22; b[50]=2;
    field.dashboard(dc,f,1000,"On");
    Test.assert(field.peerBg==0x99CCFF && field.peer[1].equals("0"));
    b[49]=2; b[50]=22;
    field.dashboard(dc,f,1000,"On");
    Test.assert(field.peerBg==0x99CCFF && field.peer[2].equals("96"));
    b[49]=29; b[50]=29;
    field.dashboard(dc,f,1100,"On");
    Test.assert(field.peerBg==0x99CCFF && field.peer[1].equals("--") && field.peer[2].equals("--"));
    b[43]=4; b[48]=19;
    field.dashboard(dc,f,1099,"On");
    Test.assert(field.peerBg==0x99CCFF);
    field.dashboard(dc,f,1100,"On");
    Test.assert(field.peerBg==0xCC9933);
    b[48]=1;
    field.dashboard(dc,f,1100,"On");
    Test.assert(field.peerBg==0x99CCFF);
    return true;
}

(:test)
function offlineRows(logger) {
    var canvas=Toybox.Graphics.createBufferedBitmap({:width=>246,:height=>322}).get();
    var dc=canvas.getDc();
    var l=mappedLink(), field=new CaptureRadar(l), f=l.frames;
    feedM5(l,m63map9(),1000);
    var b=f.latest.body as ByteArray;
    field.measuredAt=1000; field.activeNumber=111;
    b[44]=0; b[45]=0; b[46]=0;
    Test.assert(!field.oldRow(b,42,0));
    Test.assert(field.dashboard(dc,f,1000,"On")==1);
    Test.assert(field.peer[1].equals("0") && field.peer[2].equals("0"));
    b[48]=19;
    Test.assert(!field.oldRow(b,42,99) && field.oldRow(b,42,100));
    b[48]=29;
    Test.assert(field.dashboard(dc,f,1099,"On")==1 && field.footer.equals("MAP P01  1/1"));
    Test.assert(field.dashboard(dc,f,1100,"On")==1 && field.peer[1].equals("OFF"));
    Test.assert(field.footer.equals("MAP P01  0/0"));
    b[43]=2; b[48]=99;
    Test.assert(field.dashboard(dc,f,1099,"On")==1);
    Test.assert(field.dashboard(dc,f,1100,"On")==0);
    // Assioma is still selected on Edge but offline on the receiver.
    b[48]=35; b[16]=29; b[18]=75;
    field.activeNumber=222;
    Test.assert(field.dashboard(dc,f,1200,"On")==1);
    Test.assert(field.footer.equals("MAP ?  1/1") && field.peer[0].equals("P01"));
    Test.assert(field.avg[1].equals("29") && field.avg[2].equals("75"));
    feedM5(l,m63map10(),2000);
    Test.assert(field.dashboard(dc,f,2000,"On")==1 && field.footer.equals("MAP P02  1/1"));
    return true;
}

(:test)
function personalIcons(logger) {
    var canvas=Toybox.Graphics.createBufferedBitmap({:width=>246,:height=>322}).get();
    var l=mappedLink(), field=new CaptureRadar(l);
    field.dashboard(canvas.getDc(),l.frames,0,"On");
    Test.assert(field.firstCell.equals("ME"));
    field.observeSelf(0,111,70,80);
    field.observeSelf(1000,111,80,75);
    Test.assert(field.selfIcon(1000)==2);
    field.dashboard(canvas.getDc(),l.frames,1000,"On");
    Test.assert(field.firstCell.equals(""));
    field.observeSelf(2000,222,80,75);
    Test.assert(field.selfIcon(2000)<0);
    field.observeSelf(3000,222,0,75);
    field.dashboard(canvas.getDc(),l.frames,3000,"On");
    Test.assert(field.firstCell.equals("ME"));
    field.observeSelf(4000,222,320,75);
    field.observeSelf(5000,222,330,75);
    Test.assert(field.selfIcon(5000)==0 && field.selfIcon(7000)<0);
    field.observeSelf(6000,222,330,null);
    Test.assert(field.selfIcon(6000)<0);
    return true;
}

// Paint between notifications, including when the next frame starts with its map.
(:test)
function paintDuringFragments(logger) {
    var canvas=Toybox.Graphics.createBufferedBitmap({:width=>246,:height=>322}).get();
    var dc=canvas.getDc();
    for (var n=1;n<=2;n++) {
        var l=mappedLink(), field=new CaptureRadar(l), f=l.frames;
        var p=m63map9();
        if (n==1) {
            p[0][12]=1; p[0][13]=1; p[0][14]=0; p[0][15]=1;
            p[5][4]=3; p[5][7]=1;
            for (var j=14;j<20;j++) { p[5][j]=0; }
            for (var k=0;k<6;k++) { p[k][5]=4; }
            l.receivePacket(p[5],1000);
            for (var i=0;i<3;i++) { l.receivePacket(p[i],1000); }
        } else { feedM5(l,p,1000); }
        field.measuredAt=1000; field.activeNumber=111;
        Test.assert(field.dashboard(dc,f,1000,"On")==n-1);
        var next=m63swap10();
        for (var a=5;a>0;a--) {
            l.receivePacket(next[a],2000);
            Test.assert(field.dashboard(dc,f,2000,"On")==n-1);
            Test.assert(field.footer.equals(n==1 ? "MAP P01  0/0" : "MAP P01  1/1"));
        }
        l.receivePacket(next[0],2100);
        Test.assert(field.dashboard(dc,f,2100,"On")==1 && field.footer.equals("MAP P02  1/1"));
    }
    return true;
}

(:test)
function partialSnapshotTimeout(logger) {
    var l=mappedLink(), f=l.frames;
    feedM5(l,m63map9(),1000);
    l.receivePacket(m63map10()[0],2000);
    Test.assert(f.sourceFor(111,2999)==1);
    Test.assert(!f.usable(3000) && f.sourceFor(111,3000)==null);
    f.reset();
    Test.assert(!f.mapReady(3001));
    return true;
}

(:test)
function dynamicDiscovery(logger) {
    var l=mappedLink(), f=l.frames, field=new CaptureRadar(l);
    var canvas=Toybox.Graphics.createBufferedBitmap({:width=>246,:height=>322}).get();
    var dc=canvas.getDc();
    feedM5(l,m63discover8(),1000);
    Test.assert(f.mapReady(1000) && f.sourceFor(222,1000)==null);
    feedM5(l,m63discover9(),2000);
    field.measuredAt=2000;
    field.activeNumber=222;
    Test.assert(f.sourceFor(222,2000)==1 && field.dashboard(dc,f,2000,"On")==0);
    feedM5(l,m63discover10(),3000);
    Test.assert(f.sourceFor(111,3000)==2 && field.dashboard(dc,f,3000,"On")==1);
    Test.assert(field.peer[0].equals("P02"));
    field.activeNumber=111;
    Test.assert(field.dashboard(dc,f,3000,"On")==1 && field.peer[0].equals("P01"));
    feedM5(l,m63discover11(),7000);
    Test.assert(f.mapReady(7000) && field.dashboard(dc,f,7000,"On")==0);
    feedM5(l,m63discover12(),8000);
    Test.assert(f.sourceFor(222,8000)==1 && f.sourceFor(111,8000)==null);
    feedM5(l,m63discover14(),9000);
    Test.assert(!f.usable(9000) && f.bad==0);
    return true;
}
