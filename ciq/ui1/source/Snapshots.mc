import Toybox.Lang;

enum { NORMAL, WEAK, OFFLINE }
const PAGE_MS = 5000;
const PAGE_COUNT = 16;

class RiderDisplay {
    var label, watts, mean60W, rpm;
    var historyW as Array;
    var behavior = 0;
    var reception = NORMAL;

    function initialize(id, w, mean, cadence, history) {
        label=id;
        watts=w;
        mean60W=mean;
        rpm=cadence;
        historyW=history;
    }
}

class DisplaySnapshot {
    var heading, localRider, average;
    var peers as Array;
    function initialize(title, myself, group, others) {
        heading=title;
        localRider=myself;
        average=group;
        peers=others;
    }
}

// These are drawing fixtures. No state, ranking or measurements are inferred.
class DemoPages {
    static function indexAt(ms) {
        return (ms / PAGE_MS) % PAGE_COUNT;
    }

    // Twelve hand-picked heights expanded into 60 display slots.
    static function sample(id, watts, mean, cadence, heights as Array) as RiderDisplay {
        var values = new [60];
        for (var i=0; i<59; i++) {
            values[i]=heights[i/5]+((i*17)%23)-11;
        }
        values[59]=watts;
        return new RiderDisplay(id,watts,mean,cadence,values);
    }

    static function page(index) as DisplaySnapshot {
        var localRider=sample("ME",260,239,91,[210,232,246,203,208,235,283,284,251,213,227,248]);
        var avg=sample("AVG",270,245,89,[211,228,227,249,244,240,253,248,257,259,262,268]);
        var a=sample("P03",487,294,103,[245,235,220,257,260,269,242,238,293,309,368,455]);
        var b=sample("P07",306,303,94,[270,303,332,318,301,293,297,305,301,307,303,311]);
        var c=sample("P01",209,280,86,[225,254,274,313,372,451,386,312,241,205,201,210]);
        var d=sample("P12",255,259,88,[261,253,250,235,264,271,261,253,244,260,253,261]);
        var e=sample("P05",280,229,79,[185,180,205,241,284,243,192,205,255,231,261,288]);
        var peers=[a,b,c,d,e];
        switch (index) {
            case 0:
                peers=[];
                avg=new RiderDisplay("AVG",null,null,null,new [60]);
                break;
            case 1: peers=[a,b]; break;
            case 2: break;
            case 3: peers=[a,b,c,d]; break;
            case 4:
                peers=[
                    sample("P03",76,88,62,[81,79,93,100,96,82,81,75,88,91,90,83]),
                    new RiderDisplay("P07",0,0,0,blankCoast()),
                    sample("P01",375,322,94,[260,280,290,324,332,319,350,343,348,341,350,360]),
                    sample("P12",814,348,116,[265,271,257,253,264,269,260,254,255,270,410,752])
                ];
                break;
            case 5:
                peers=[a,
                    sample("P07",558,292,108,[185,190,192,201,209,200,203,350,350,357,510,550]),
                    sample("P01",164,225,83,[160,166,170,169,163,166,168,185,428,595,175,164]),
                    sample("P12",101,263,71,[295,290,288,293,301,304,300,291,296,287,122,105])];
                break;
            case 6:
                peers=[b,d,
                    sample("P01",286,264,53,[248,252,246,242,267,260,271,279,283,274,281,286]),
                    sample("P05",213,191,122,[164,183,194,173,181,192,185,175,191,200,218,210])];
                break;
            case 7: peers=[a,b,c,d]; break;
            case 8:
                b.reception=WEAK;
                c.reception=WEAK;
                d.behavior=10;
                d.reception=WEAK;
                break;
            case 9:
                b.reception=OFFLINE;
                b.watts=null;
                b.rpm=null;
                for (var j=51;j<60;j++) { b.historyW[j]=null; }
                break;
            case 10:
                a.behavior=5;
                a.historyW=new [60];
                a.historyW[55]=325;
                a.historyW[56]=410;
                a.historyW[57]=468;
                a.historyW[58]=513;
                a.historyW[59]=487;
                c.reception=WEAK;
                peers=[a,b,c,d];
                break;
            case 11:
                for (var t=15;t<34;t++) { c.historyW[t]=null; }
                break;
            case 12:
                a=sample("P03",1286,1024,121,[780,912,948,985,1054,1096,1087,1132,1042,962,1041,1200]);
                a.behavior=4;
                peers=[a,b,c,d,e];
                break;
            case 13:
                a.watts=800;
                for (var s=0;s<60;s++) { a.historyW[s]=s<55 ? 200 : 800; }
                break;
            case 14:
                a.watts=800;
                for (var n=0;n<60;n++) { a.historyW[n]=n<55 ? 200 : 800; }
                peers=[b,a,c,d,e];
                break;
            case 15:
                a.watts=0;
                a.rpm=0;
                b.watts=null;
                b.mean60W=null;
                b.rpm=null;
                for (var v=45;v<60;v++) { a.historyW[v]=0; b.historyW[v]=null; }
                break;
        }
        if (index>=4 && index<=6) {
            for (var k=0;k<4;k++) { peers[k].behavior=(index-4)*4+k+1; }
        }
        return new DisplaySnapshot("UI1  "+(index+1).format("%02d")+"/16",localRider,avg,peers);
    }

    static function blankCoast() {
        var zeros=new [60];
        for (var i=0;i<60;i++) { zeros[i]=0; }
        return zeros;
    }
}
