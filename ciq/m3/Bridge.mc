import Toybox.Application;
import Toybox.Lang;
import Toybox.Activity;
import Toybox.Graphics;
import Toybox.System;
import Toybox.WatchUi;

class BridgeApp extends Application.AppBase {
    var link;
    function initialize() { AppBase.initialize(); }
    function getInitialView() as [Views] or [Views, InputDelegates] {
        link=new Link();
        var field=new BridgeField(link);
        // Offline tests inject notification bytes without registering a radio profile.
        if (!DEMO) { link.begin(); }
        return [field];
    }
    function onStop(state) as Void { if (link!=null) { link.stop(); } }
}

class LocalHistory {
    var rows as Array<Array or Null> =new [64];
    var cursor=0, matched=null, segment=null;
    function add(r,f) {
        if (segment!=null && segment!=r.segment) { f.clearClock(); }
        segment=r.segment;
        var now=r.edgeMs;
        var prev=rows[(cursor+63)%64];
        var fresh=f.usable(now) && (prev==null || prev[8]!=f.arrival);
        var b=f.latest.body as ByteArray;
        rows[cursor]=[now,segment,r.timerState,r.speedMps,r.hrBpm,r.hrZone,r.powerW,r.cadenceRpm,
            f.arrival,fresh ? b[7] : null,fresh && b[8]!=255 ? b[8] : null,fresh ? b[9] : null];
        cursor=(cursor+1)%64;
        match(f);
    }
    function match(f) {
        matched=null; f.alignment=null;
        if (f.mapped==null || !f.validNow) { return; }
        for (var i=0; i<64; i++) {
            var row=rows[(cursor+63-i)%64] as Array?;
            if (row==null || row[1]!=segment) { break; }
            var diff=row[0]-f.mapped;
            if (diff < -1000) { break; }
            if (diff<=1000 && (matched==null || diff.abs()<f.alignment.abs())) {
                f.alignment=diff; matched=row;
            }
        }
    }
}

class BridgeField extends RadarField {
    var link, lowFree=null, started=null;
    function initialize(l) { RadarField.initialize(); link=l; }
    function compute(info as Activity.Info) as Void {
        RadarField.compute(info);
        if (started==null) { started=rider.edgeMs; }
        var free=System.getSystemStats().freeMemory;
        if (lowFree==null || free<lowFree) { lowFree=free; }
        link.poll(rider.edgeMs);
        link.history.add(rider,link.frames);
    }
    function onTimerReset() as Void {
        RadarField.onTimerReset();
        link.history=new LocalHistory();
        link.frames.clearClock();
    }
    function val(n) { return n==null ? "--" : n.toString(); }
    function quantity(n) { return n==255 ? "--" : n.toString(); }
    function line(dc,i,color,str) {
        var w=dc.getWidth();
        text(dc,w/2,(2*i+1)*dc.getHeight()/20,w-4,Graphics.FONT_TINY,color,str);
    }
    function sourceCells(b as ByteArray,i) as Array<String> {
        var bits=b[i+1];
        return ["P"+b[i].format("%02d"),
            (bits&8)!=0 ? u16(b,i+2).toString() : "--",
            (bits&16)!=0 ? b[i+4].toString() : "--",
            (bits&32)!=0 ? (b[i+5]>127 ? b[i+5]-256 : b[i+5]).toString() : "--"];
    }
    var edges as Array<Number> = [0,23,52,76,100];
    var sizes = [Graphics.FONT_LARGE,Graphics.FONT_MEDIUM,Graphics.FONT_SMALL,
                 Graphics.FONT_TINY,Graphics.FONT_XTINY];
    function fitLabel(dc,x,y,width,height,color,value) {
        for (var n=0;n<(sizes as Array).size();n++) {
            var font=(sizes as Array)[n];
            if (dc.getFontHeight(font)<=height && dc.getTextWidthInPixels(value,font)<=width) {
                text(dc,x,y,width,font,color,value);
                return;
            }
        }
        text(dc,x,y,width,Graphics.FONT_XTINY,color,"--");
    }
    function tableLine(dc,y,height,cells as Array<String>,color) {
        var w=dc.getWidth();
        for (var j=0;j<4;j++) {
            var left=w*edges[j]/100, right=w*edges[j+1]/100;
            if ((j==1 || j==2) && color!=PALE && !cells[j].equals("--")) {
                var digits=Graphics.FONT_NUMBER_MILD;
                if (dc.getFontHeight(digits)<=height && dc.getTextWidthInPixels(cells[j],digits)<=right-left-3) {
                    text(dc,(left+right)/2,y,right-left-3,digits,j==1 && color==WHITE ? MINT : color,cells[j]);
                    continue;
                }
            }
            fitLabel(dc,(left+right)/2,y,right-left-3,height,
                j==1 && color==WHITE ? MINT : color,cells[j]);
        }
    }
    // Snapshot ages are in tenths of a second. Include time spent on Edge.
    function oldRow(b as ByteArray,i,elapsed) {
        var bits=b[i+1];
        return (bits&4)==0 || b[i+6]*100+elapsed>=2000 ||
            ((bits&8)!=0 && b[i+7]*100+elapsed>=2000) ||
            ((bits&16)!=0 && b[i+8]*100+elapsed>=2000);
    }
    function groupCells(b as ByteArray,count) as Array<String> {
        var watts=0, rpm=0, nw=0, nr=0;
        for (var k=0;k<count;k++) {
            var i=14+k*28, bits=b[i+1];
            if ((bits&4)==0) { continue; }
            if ((bits&8)!=0) { watts+=u16(b,i+2); nw++; }
            if ((bits&16)!=0) { rpm+=b[i+4]; nr++; }
        }
        return ["AVG",nw==0 ? "--" : ((watts+nw/2)/nw).toString(),
            nr==0 ? "--" : ((rpm+nr/2)/nr).toString(),""];
    }
    function drawRow(dc,top,r,cells,bg,fg) {
        dc.setColor(bg,Graphics.COLOR_TRANSPARENT);
        dc.fillRectangle(0,top,dc.getWidth(),r-1);
        tableLine(dc,top+r/2,r-2,cells,fg);
    }
    // Each transparent badge contains the avatar and its Chinese character.
    var aliases=[Rez.Drawables.Nick0,Rez.Drawables.Nick1,Rez.Drawables.Nick2,Rez.Drawables.Nick3];
    var labels as Array = new [4];
    function demoName(id,sid) {
        var n=(sid+id-1)%4;
        if (labels[n]==null) { labels[n]=WatchUi.loadResource((aliases as Array)[n]); }
        return labels[n];
    }
    // Expand only the two-source demo for layout preview. Never mutate the BLE snapshot.
    function preview(b as ByteArray,seq) as ByteArray {
        var rows=new [126]b;
        for (var n=14;n<70;n++) { rows[n]=b[n]; }
        for (var k=2;k<4;k++) {
            var i=14+28*k;
            rows[i]=k+1; rows[i+1]=62;
            rows[i+2]=100+20*k+(seq+7*k)%35;
            rows[i+4]=75+k*3; rows[i+5]=210-k;
            rows[i+6]=1; rows[i+7]=1; rows[i+8]=1;
        }
        return rows;
    }
    function dashboard(dc,f,now,phase) as Number {
        var h=dc.getHeight(), w=dc.getWidth(), band=h/10;
        var ok=f.usable(now), b=f.latest.body as ByteArray;
        var count=ok ? b[6] : 0;
        if (f.mode==1 && count==2 && b[14]==1 && b[42]==2) {
            b=preview(b,f.last); count=4;
        }
        var shown=count>4 ? 4 : count;
        var r=(h-2*band)/6;
        tableLine(dc,band/2,band,["ID","W","rpm","dBm"],PALE);
        drawRow(dc,band,r,["ME",val(rider.powerW),val(rider.cadenceRpm),""],0x003366,WHITE);
        drawRow(dc,band+r,r,groupCells(b,count),0x006666,WHITE);
        for (var k=0;k<shown;k++) {
            var i=14+28*k;
            var bg=oldRow(b,i,now-f.arrival) ? 0xCC9933 : 0x99CCFF;
            var cells=sourceCells(b,i);
            var named=f.mode==1 && b[i]<=4;
            if (named) { cells[0]=""; }
            drawRow(dc,band+(2+k)*r,r,cells,bg,Graphics.COLOR_BLACK);
            if (named) {
                var badge=demoName(b[i],f.sid);
                dc.drawBitmap((w*edges[1]/100-badge.getWidth())/2,
                    band+(2+k)*r+(r-badge.getHeight())/2,badge);
            }
        }
        // Keep the last band available for event messages.
        var status=f.modeText()+"  "+phase;
        if (ok) { status+="  "+shown+"/"+count; }
        fitLabel(dc,w/2,h-band/2,w-4,band,ok ? MINT : 0xFFCC66,status);
        return shown;
    }
    function onUpdate(dc as Graphics.Dc) as Void {
        var f=link.frames;
        var now=System.getTimer();
        dc.setColor(WHITE,INK); dc.clear();
        var title=IS_M5 ? "M5 "+f.modeText() : "M3 DEMO";
        var phase=link.phase.equals("Stream") ? (f.expired ? "Stale" : (IS_M5 ? "On" : "Demo")) : link.phase;
        if (IS_M5) { dashboard(dc,f,now,phase); return; }
        line(dc,0,MINT,title+" / "+phase+" / "+WatchUi.loadResource(timerLabel()));
        line(dc,1,WHITE,rider.speedText()+" km/h   "+val(rider.hrBpm)+" bpm   "+
             (rider.hrZone==null ? WatchUi.loadResource(zoneLabel()) : "Z"+rider.hrZone));
        line(dc,2,WHITE,val(rider.powerW)+" W   "+val(rider.cadenceRpm)+" rpm   #"+rider.samples);
        var ok=f.usable(now);
        var b=f.latest.body as ByteArray;
        var kind=f.mode==null ? "--" : (f.mode==1 ? "SIM" : "ANT");
        var bound=f.sid==null ? "" : ((f.caps&4)!=0 ? " A" : " ?");
        line(dc,3,MINT,kind+(IS_M5 ? bound : "")+"  all / peer / W");
        line(dc,4,WHITE,ok ? quantity(b[7])+" / "+quantity(b[8])+" / "+quantity(b[9]) :
            (f.expired ? "Expired  --" : "-- / -- / --"));
        var detail="--";
        if (ok && b[6]>0) {
            var i=14+28*((now/3000)%b[6]);
            detail="P"+b[i]+"  "+((b[i+1]&8)!=0 ? u16(b,i+2).toString() : "--")+" W  "+
                ((b[i+1]&16)!=0 ? b[i+4].toString() : "--")+" rpm  "+
                ((b[i+1]&32)!=0 ? (b[i+5]>127 ? b[i+5]-256 : b[i+5]).toString() : "--")+" dBm";
        }
        line(dc,5,WHITE,detail);
        line(dc,6,WHITE,"RX "+f.complete+" gap "+f.gaps+" err "+f.bad+f.lastError);
        line(dc,7,WHITE,"sid "+val(f.sid)+"  seq "+val(f.last)+"  C"+link.reconnects);
        line(dc,8,WHITE,"dt "+val(ok ? f.alignment : null)+" res "+val(ok ? f.residual : null)+" ms R"+f.rebases);
        line(dc,9,MINT,val(started==null ? null : (now-started)/1000)+"s  "+val(rider.intervalMs)+"ms  min "+val(lowFree==null ? null : lowFree/1024)+"K");
    }
}
