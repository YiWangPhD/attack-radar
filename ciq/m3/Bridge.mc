import Toybox.Application;
import Toybox.AntPlus;
import Toybox.Lang;
import Toybox.Activity;
import Toybox.Graphics;
import Toybox.System;
import Toybox.WatchUi;

function configureReceiver(link) {
    link.frames=new Frames();
    link.history=new LocalHistory();
}

class BridgeApp extends Application.AppBase {
    var link;
    function initialize() { AppBase.initialize(); }
    function getInitialView() as [Views] or [Views, InputDelegates] {
        link=new Link();
        var field=new BridgeField(link);
        // Offline tests inject notification bytes without registering a radio profile.
        if (!DEMO) { link.begin(); }
        if (link.universal()) { return [field,new ReceiverTap(field)]; }
        return [field];
    }
    function onStop(state) as Void { if (link!=null) { link.stop(); } }
}

class ReceiverTap extends WatchUi.InputDelegate {
    var field;
    function initialize(f) { InputDelegate.initialize(); field=f; }
    function onTap(evt as WatchUi.ClickEvent) as Boolean {
        return field.tapReceiver(evt.getCoordinates()[1],System.getTimer());
    }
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
    var powerMeter, activeNumber, measuredAt;
    function initialize(l) {
        RadarField.initialize();
        link=l;
        if (IS_M63 && !DEMO) {
            try { powerMeter=new AntPlus.BikePower(null); }
            catch (ex) { powerMeter=null; }
        }
    }
    var personal=new EffortWindow(), lastSample=null;
    function observeSelf(now,number,watts,rpm) {
        if (lastSample==null || now<=lastSample || now-lastSample>=2000 ||
            number!=personal.source || watts==null || watts<=0 || rpm==null || rpm<=0) {
            personal.count=0;
            personal.badge=-1;
        }
        lastSample=now;
        personal.source=number;
        if (watts!=null && watts>0 && rpm!=null && rpm>0) { personal.sample(watts); }
    }
    function selfIcon(now) {
        if (lastSample==null || now<lastSample || now-lastSample>=2000) { return -1; }
        return personal.badge;
    }
    function pollMeter(now) {
        activeNumber=null;
        measuredAt=now;
        if (powerMeter==null) { return; }
        try {
            var state=powerMeter.getDeviceState();
            if (state!=null && state.state==AntPlus.DEVICE_STATE_TRACKING) {
                activeNumber=state.deviceNumber;
            }
        } catch (ex) { activeNumber=null; }
    }
    function currentSource(f as Frames,now) {
        if (measuredAt==null || now<measuredAt || now-measuredAt>=3000) { return null; }
        return f.sourceFor(activeNumber,now);
    }
    function mapLabel(f as Frames,now,source) {
        if (!f.mapReady(now)) { return "MAP --"; }
        if (measuredAt==null || now<measuredAt || now-measuredAt>=3000 || activeNumber==null) {
            return "MAP No ID";
        }

        return source==null ? "MAP ?" : "MAP P"+source.format("%02d");
    }
    function compute(info as Activity.Info) as Void {
        RadarField.compute(info);
        if (started==null) { started=rider.edgeMs; }
        var free=System.getSystemStats().freeMemory;
        if (lowFree==null || free<lowFree) { lowFree=free; }
        if (IS_M63) {
            pollMeter(rider.edgeMs);
            observeSelf(rider.edgeMs,activeNumber,rider.powerW,rider.cadenceRpm);
        }
        link.poll(rider.edgeMs);
        link.history.add(rider,link.frames);
    }
    function onTimerReset() as Void {
        RadarField.onTimerReset();
        link.history=new LocalHistory();
        link.frames.clearClock();
        lastSample=null; measuredAt=null; activeNumber=null;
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
                // The font already fits. Avoid another stack frame on Edge.
                dc.setColor(color,Graphics.COLOR_TRANSPARENT);
                dc.drawText(x,y,font,value,Graphics.TEXT_JUSTIFY_CENTER | Graphics.TEXT_JUSTIFY_VCENTER);
                return;
            }
        }
        dc.setColor(color,Graphics.COLOR_TRANSPARENT);
        dc.drawText(x,y,Graphics.FONT_XTINY,"--",Graphics.TEXT_JUSTIFY_CENTER | Graphics.TEXT_JUSTIFY_VCENTER);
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
        return averageAt(b,count,0);
    }
    function averageAt(b as ByteArray,count,elapsed) as Array<String> {
        var watts=0, rpm=0, nw=0, nr=0;
        for (var k=0;k<count;k++) {
            var i=14+k*28, bits=b[i+1];
            if ((bits&4)==0 || b[i+6]*100+elapsed>=3000) { continue; }
            if ((bits&8)!=0 && b[i+7]*100+elapsed<3000) { watts+=u16(b,i+2); nw++; }
            if ((bits&16)!=0 && b[i+8]*100+elapsed<3000) { rpm+=b[i+4]; nr++; }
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
    var aliases=[Rez.Drawables.Nick0,Rez.Drawables.Nick1,Rez.Drawables.Nick2,Rez.Drawables.Nick3,Rez.Drawables.Surge];
    var labels as Array = new [5];
    function behaviorBadge(n) {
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
    function paintIcon(dc,w,top,r,icon) {
        var badge=behaviorBadge(icon);
        dc.drawBitmap((w*edges[1]/100-badge.getWidth())/2,
            top+(r-badge.getHeight())/2,badge);
    }
    // Store snapshot row indexes so the selected rider keeps its own icon.
    var selected as Array<Number> = [-1,-1,-1,-1];
    var scores as Array<Number> = [-3,-3,-3,-3];
    function rankPeers(f as Frames,b as ByteArray,count,own,elapsed) {
        var peers=0, attack=-1, best=-2;
        for (var j=0;j<4;j++) { selected[j]=-1; scores[j]=-3; }
        for (var k=0;k<count;k++) {
            var i=14+28*k;
            if (b[i]==own) { continue; }
            var age=b[i+6]*100+elapsed;
            var score=-2;
            if ((b[i+1]&4)==0 || age>=3000) {
                if (own==null || age>=10000) { continue; }
            } else {
                peers++;
                score=u16(b,16+34*count+2*k);
                if (score==65535) { score=-1; }
            }
            for (var pos=0;pos<4;pos++) {
                if (score<=scores[pos]) { continue; }
                for (var n=3;n>pos;n--) {
                    scores[n]=scores[n-1]; selected[n]=selected[n-1];
                }
                scores[pos]=score; selected[pos]=k;
                break;
            }
        }
        // A lower-ranked surge can replace fourth place, never duplicate a leader.
        if (peers>4) {
            for (var x=0;x<count;x++) {
                if (x==selected[0] || x==selected[1] || x==selected[2]) { continue; }
                var row=14+28*x, effort=f.efforts[x];
                if (b[row]==own || effort==null || effort.source!=b[row] ||
                    effort.badge!=4 || oldRow(b,row,elapsed)) { continue; }
                var watts=u16(b,16+34*count+2*x);
                if (watts!=65535 && watts>best) { attack=x; best=watts; }
            }
            if (attack>=0) { selected[3]=attack; }
        }
        return peers;
    }
    var painted=null, pageStart=0, tapHeight=0, allowSwitch=false;
    function tapReceiver(y,now) {
        if (tapHeight<=0 || !link.phase.equals("Scan")) { return false; }
        var list=link.receivers;
        if (painted!=null && list.manual) {
            var idx=(y*6/tapHeight).toNumber()-1;
            if (idx>=0 && idx<painted.size()) { link.choose((painted as Array)[idx],now); }
            else if (idx==4) { pageStart+=4; }
            painted=null;
            return true;
        }
        if (allowSwitch && y>=tapHeight-tapHeight/10) {
            list.manual=true;
            allowSwitch=false;
            return true;
        }
        return false;
    }
    function drawReceivers(dc,now) {
        var list=link.receivers;
        list.expire(now);
        var w=dc.getWidth(), h=tapHeight/6;
        if (pageStart>=list.rows.size()) { pageStart=0; }
        painted=[];
        fitLabel(dc,w/2,h/2,w-4,h,MINT,"Select Radar");
        for (var i=pageStart;i<list.rows.size() && i<pageStart+4;i++) {
            var row=(list.rows as Array)[i] as Array;
            var y=(i-pageStart+1)*h;
            dc.setColor(i%2==0 ? 0x1C364A : 0x102636,INK);
            dc.fillRectangle(0,y,w,h-1);
            fitLabel(dc,w/2,y+h/2,w-4,h,WHITE,row[0]+"   "+row[2].toString()+" dBm");
            painted.add(row[0]);
        }
        fitLabel(dc,w/2,5*h+h/2,w-4,h,MINT,list.rows.size()>4 ? "Next >" : "Scanning...");
    }
    function dashboard(dc,f as Frames,now,phase) as Number {
        var h=dc.getHeight(), w=dc.getWidth(), band=h/10;
        var ok=f.usable(now), b=f.latest.body as ByteArray;
        var count=ok ? b[6] : 0;
        if (f.mode==1 && count==2 && b[14]==1 && b[42]==2) {
            b=preview(b,f.last); count=4;
        }
        // Use the same match for the footer and the peer list. AVG keeps all sources.
        var mapped=IS_M63 && f.version>=2;
        var own=mapped ? currentSource(f,now) : null;
        var shown=0, total=0, onlineShown=0;
        var elapsed=mapped && ok ? now-f.arrival : 0;
        if (f.version==4) { total=rankPeers(f,b,count,own,elapsed); }
        var r=(h-2*band)/6;
        tableLine(dc,band/2,band,["ACT","W","rpm","dBm"],PALE);
        var mine=IS_M63 ? selfIcon(now) : -1;
        drawRow(dc,band,r,[mine<0 ? "ME" : "",val(rider.powerW),val(rider.cadenceRpm),""],0x003366,WHITE);
        if (mine>=0) { paintIcon(dc,w,band,r,mine); }
        drawRow(dc,band+r,r,averageAt(b,count,elapsed),0x006666,WHITE);
        if (f.version==4) { count=4; }
        for (var k=0;k<count;k++) {
            var i=14+28*(f.version==4 ? selected[k] : k);
            if (i<14) { break; }
            if (mapped ? b[i]==own : (f.mode==0 && (b[i+1]&3)==1)) { continue; }
            var ageMs=b[i+6]*100+elapsed;
            var offline=mapped && ((b[i+1]&4)==0 || ageMs>=3000);
            // Only a confirmed peer gets a temporary offline row.
            if (offline && (own==null || ageMs>=10000)) { continue; }
            if (f.version!=4 && !offline) { total++; }
            if (shown>=4) { continue; }
            var stale=oldRow(b,i,now-f.arrival);
            // Mapped rows warn only on RX silence. Keep metric ages for badges.
            var bg=(mapped ? (offline || ageMs>=2000) : stale) ? 0xCC9933 : 0x99CCFF;
            var cells=sourceCells(b,i);
            if (offline) {
                cells[1]="OFF"; cells[2]="--"; cells[3]="--";
            } else {
                onlineShown++;
                if (mapped && b[i+7]*100+elapsed>=3000) { cells[1]="--"; }
                if (mapped && b[i+8]*100+elapsed>=3000) { cells[2]="--"; }
            }
            var icon=-1;
            if (f.mode==1) { icon=shown; }
            else if (!stale) {
                var effort=f.efforts[mapped ? (i-14)/28 : shown];
                if (effort!=null && effort.source==b[i]) { icon=effort.badge; }
            }
            if (icon>=0) { cells[0]=""; }
            else if (!mapped) { cells[0]="--"; }
            drawRow(dc,band+(2+shown)*r,r,cells,bg,Graphics.COLOR_BLACK);
            if (icon>=0) { paintIcon(dc,w,band+(2+shown)*r,r,icon); }
            shown++;
        }
        // Keep the last band available for event messages.
        var status=f.modeText()+"  "+phase;
        if (mapped) { status=mapLabel(f,now,own); }
        if (link.universal()) {
            var id=link.receivers.selected;
            if (id==null) { id=link.receivers.saved; }
            if (id!=null) {
                var detail=ok && mapped ? status.substring(4,status.length()) : phase;
                status=id.substring(4,8)+" "+detail;
            }
            if (allowSwitch) { status="Tap: select Radar"; }
        }
        if (ok) { status+="  "+onlineShown+"/"+total; }
        fitLabel(dc,w/2,h-band/2,w-4,band,ok ? MINT : 0xFFCC66,status);
        return shown;
    }
    function onUpdate(dc as Graphics.Dc) as Void {
        var f=link.frames;
        var now=System.getTimer();
        dc.setColor(WHITE,INK); dc.clear();
        if (link.universal()) {
            tapHeight=dc.getHeight();
            painted=null;
            allowSwitch=false;
            if (link.phase.equals("Scan")) {
                if (link.receivers.manual) { drawReceivers(dc,now); return; }
                allowSwitch=link.receivers.saved!=null && link.offlineSince!=null && now-link.offlineSince>=30000;
            }
        }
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
