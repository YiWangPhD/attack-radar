import Toybox.Activity;
import Toybox.Application;
import Toybox.Graphics;
import Toybox.Lang;
import Toybox.System;
import Toybox.WatchUi;

class UiDemo extends Application.AppBase {
    function initialize() { AppBase.initialize(); }
    function getInitialView() as [Views] or [Views, InputDelegates] {
        return [new DemoField()];
    }
}

class DemoField extends WatchUi.DataField {
    var startMs, current;
    var index=-1;
    var table;
    function initialize() {
        DataField.initialize();
        table=new RadarTable();
    }
    function compute(info as Activity.Info) as Void {}
    function onUpdate(dc as Graphics.Dc) as Void {
        var now=System.getTimer();
        if (startMs==null) { startMs=now; }
        var next=DemoPages.indexAt((now-startMs) & 0x7fffffff);
        if (next!=index) {
            current=DemoPages.page(next);
            index=next;
            System.println("UI1 "+current.heading+" elapsed="+(now-startMs)+"ms");
        }
        table.paint(dc,current);
    }
}

class RadarTable {
    const INK=0x0B1B2B;
    const BLUE=0x0955A8;
    const TEAL=0x00786E;
    const SLATE=0x40576A;
    const WHITE=0xFFFFFF;
    const BADGES=[
        Rez.Drawables.Badge01,Rez.Drawables.Badge02,Rez.Drawables.Badge03,
        Rez.Drawables.Badge04,Rez.Drawables.Badge05,Rez.Drawables.Badge06,
        Rez.Drawables.Badge07,Rez.Drawables.Badge08,Rez.Drawables.Badge09,
        Rez.Drawables.Badge10,Rez.Drawables.Badge11,Rez.Drawables.Badge12
    ];
    const FONTS=[Graphics.FONT_NUMBER_HOT,Graphics.FONT_NUMBER_MEDIUM,
        Graphics.FONT_NUMBER_MILD,Graphics.FONT_LARGE,Graphics.FONT_MEDIUM,
        Graphics.FONT_SMALL,Graphics.FONT_TINY,Graphics.FONT_XTINY];
    var width, height, chart, limit, top, pitch, idEnd, wStart, rpmStart;
    var maxW;
    var missingLabels=0;
    // Optional live connection indicator, independent of individual ANT signal strength.
    var connected=null;
    var cached as Array;
    var loaded as Array;
    function initialize() {
        cached=new [12];
        loaded=new [12];
    }

    function badge(id) {
        if (cached[id-1]==null) {
            cached[id-1]=WatchUi.loadResource(BADGES[id-1]);
        }
        loaded[id-1]=true;
        return cached[id-1];
    }

    function paint(dc,frame as DisplaySnapshot) {
        missingLabels=0;
        width=dc.getWidth();
        height=dc.getHeight();
        dc.setColor(WHITE,WHITE);
        dc.clear();
        if (height<300 || width<230) {
            text(dc,0,width,height/2,height,"1 FIELD",INK,3);
            return;
        }
        chart=(height*10>=width*15);
        limit=chart ? 5 : 4;
        top=height*(chart ? 12 : 15)/100;
        pitch=(height-top)/(limit+2);
        idEnd=width*(chart ? 16 : 23)/100;
        wStart=width*(chart ? 67 : 47)/100;
        rpmStart=width*(chart ? 85 : 76)/100;
        maxW=600;
        for (var k=0;k<12;k++) { loaded[k]=false; }
        if (chart) {
            scaleFor(frame.localRider);
            scaleFor(frame.average);
            for (var i=0;i<frame.peers.size() && i<limit;i++) { scaleFor(frame.peers[i]); }
        }
        header(dc,frame.heading);
        row(dc,frame.localRider,0);
        row(dc,frame.average,1);
        for (var j=0;j<frame.peers.size() && j<limit;j++) { row(dc,frame.peers[j],j+2); }
        for (var m=0;m<12;m++) { if (!loaded[m]) { cached[m]=null; } }
    }

    function scaleFor(r as RiderDisplay) {
        var points=r.historyW;
        for (var i=0;i<60;i++) {
            if (points[i]!=null && points[i]>maxW) { maxW=((points[i]+199)/200)*200; }
        }
    }

    function rect(dc,x,y,w,h,c) {
        dc.setColor(c,Graphics.COLOR_TRANSPARENT);
        dc.fillRectangle(x,y,w,h);
    }

    function text(dc,x,end,cy,h,value,color,first) {
        var s=value==null ? "--" : value.toString();
        if (value==null || value instanceof String) { first=3; }
        for (var i=first;i<FONTS.size();i++) {
            var font=FONTS[i];
            if (dc.getFontHeight(font)<=h && dc.getTextWidthInPixels(s,font)<=end-x-2) {
                dc.setColor(color,Graphics.COLOR_TRANSPARENT);
                dc.drawText((x+end)/2,cy,font,s,Graphics.TEXT_JUSTIFY_CENTER|Graphics.TEXT_JUSTIFY_VCENTER);
                return;
            }
        }
        missingLabels++;
        System.println("UI1 no fit: "+s+" "+(end-x)+"x"+h);
    }

    function header(dc,title) {
        var band=top*54/100;
        rect(dc,0,0,width,band,INK);
        var inset=0;
        if (connected!=null) {
            var unit=width/100;
            inset=unit*11;
            for (var j=0;j<4;j++) {
                var rise=(j+1)*band/8;
                rect(dc,unit*(2+j*2),band*3/4-rise,unit,rise,connected ? 0x66F2CE : 0x7991A2);
            }
        }
        text(dc,inset,width*60/100,band/2,band,"ATTACK RADAR",WHITE,3);
        text(dc,width*60/100,width,band/2,band,title,0x66F2CE,3);
        var h=top-band, cy=band+h/2;
        rect(dc,0,band,width,h,0xE5EBF0);
        text(dc,0,idEnd,cy,h,"ID",SLATE,3);
        text(dc,idEnd,wStart,cy,h,chart ? "60s HISTORY" : "60s W",SLATE,3);
        text(dc,wStart,rpmStart,cy,h,"W",SLATE,3);
        text(dc,rpmStart,width,cy,h,"RPM",SLATE,3);
    }

    function bars(dc,y,values as Array,color) {
        var left=idEnd+2, span=wStart-left-3;
        var bottom=y+pitch*84/100, rise=pitch*68/100;
        for (var line=1;line<=2;line++) {
            var gy=bottom-line*rise/3;
            for (var gx=left;gx<left+span-2;gx+=6) { rect(dc,gx,gy,3,1,0xA1B1BE); }
        }
        dc.setColor(color,Graphics.COLOR_TRANSPARENT);
        for (var k=0;k<60;k++) {
            var v=values[k];
            if (v==null) { continue; }
            var x=k*span/60;
            var w=(k+1)*span/60-x;
            if (w>=3) { w--; }
            var h=v*rise/maxW;
            if (h<1) { h=1; }
            dc.fillRectangle(left+x,bottom-h,w,h);
        }
    }

    function row(dc,r as RiderDisplay,n) {
        var y=top+n*pitch, cy=y+pitch/2;
        var bg=n%2==0 ? 0xF2F5F8 : WHITE;
        var color=INK;
        if (n==0) { bg=0xE6F1FF; color=BLUE; }
        if (n==1) { bg=0xDDF5EF; color=TEAL; }
        if (r.behavior==5 && n>=2) { bg=0xFFF1E8; color=0xC7420C; }
        if (r.reception!=NORMAL) { bg=0xFFF2B8; }
        rect(dc,0,y,width,pitch,bg);
        rect(dc,0,y+pitch-1,width,1,n==1 ? 0x8297AA : 0xBDC9D4);
        if (color!=INK || r.reception!=NORMAL) {
            rect(dc,0,y,width/90,pitch-1,r.reception!=NORMAL ? 0xD89B0A : color);
        }
        var off=r.reception==OFFLINE;
        var img=null;
        if (!off && n!=1 && r.behavior>0 && r.behavior<=12) { img=badge(r.behavior); }
        if (img!=null && img.getWidth()<=idEnd && img.getHeight()<=pitch) {
            dc.drawBitmap((idEnd-img.getWidth())/2,y+(pitch-img.getHeight())/2,img);
        } else {
            text(dc,0,idEnd,cy,pitch-2,r.label,color,3);
        }
        if (chart) {
            bars(dc,y,r.historyW,color==INK ? 0x3D5973 : color);
        } else {
            text(dc,idEnd,wStart,cy,pitch*81/100,off ? null : r.mean60W,INK,1);
        }
        text(dc,wStart,rpmStart,cy,pitch-2,off ? "OFF" : r.watts,color,0);
        text(dc,rpmStart,width,cy,pitch*76/100,off ? null : r.rpm,SLATE,1);
    }
}
