import Toybox.BluetoothLowEnergy;
import Toybox.Lang;
import Toybox.System;
using Toybox.BluetoothLowEnergy as Ble;

// Public receiver IDs select a board. They do not authenticate it.
class ReceiverList {
    var saved=null, selected=null, first=null, manual=false;
    var rows as Array<Array> = [];
    function accepts(name) {
        if (!(name instanceof String) || name.length()!=8 || !name.substring(0,2).equals("AR")) { return false; }
        for (var i=2;i<8;i++) {
            if ("0123456789ABCDEF".find(name.substring(i,i+1))==null) { return false; }
        }
        return true;
    }
    function clearRows() { rows=[]; first=null; }
    function expire(now) {
        for (var i=rows.size()-1;i>=0;i--) {
            if (now-rows[i][1]>=5000) { rows.remove(rows[i]); }
        }
        if (rows.size()==0) { first=null; }
    }
    function observe(name,now,rssi,result) {
        if (!accepts(name) || (!manual && saved!=null && !saved.equals(name))) { return; }
        expire(now);
        if (first==null) { first=now; }
        for (var i=0;i<rows.size();i++) {
            if (rows[i][0].equals(name)) {
                rows[i][1]=now; rows[i][2]=rssi; rows[i][3]=result; return;
            }
        }
        if (rows.size()>0) { manual=true; }
        if (rows.size()<12) {
            rows.add([name,now,rssi,result]);
            // Rank on discovery, not on every RSSI fluctuation.
            for (var j=rows.size()-1;j>0 && rows[j-1][2]<rssi;j--) {
                var tmp=rows[j]; rows[j]=rows[j-1]; rows[j-1]=tmp;
            }
        }
    }
    function candidate(now) {
        expire(now);
        if (manual || rows.size()!=1 || (saved==null && now-first<3000)) { return null; }
        return rows[0][0];
    }
    function findRow(name,now) as Array or Null {
        expire(now);
        for (var i=0;i<rows.size();i++) {
            if (rows[i][0].equals(name)) { return rows[i]; }
        }
        return null;
    }
}

class Link extends BluetoothLowEnergy.BleDelegate {
    const SERVICE=Ble.longToUuid(0x2fe89324f44c49d1L,0x9a7db84970d97812L);
    const STATUS=Ble.longToUuid(0x2fe89325f44c49d1L,0x9a7db84970d97812L);
    const DATA=Ble.longToUuid(0x2fe89326f44c49d1L,0x9a7db84970d97812L);
    const TARGET=0x41520301;
    var frames, device=null, phase="Off", since=0, reconnects=0;
    var history, receiverVersion=4, remember=!DEMO;
    var resubscribed=false;
    var receivers=null, offlineSince=null;
    function universal() { return RADAR_NAME.equals("*"); }
    function secure() { return !universal() && RADAR_NAME.length()>0; }
    function acceptsName(name) {
        if (universal()) { return receivers.accepts(name); }
        if (secure()) { return name!=null && RADAR_NAME.equals(name); }
        return !IS_M5 || name==null || name.equals("") || name.equals("AR-M5");
    }
    var registered=false, stopping=false, attempts=0;
    function initialize() {
        BleDelegate.initialize();
        configureReceiver(self);
        if (universal()) { receivers=new ReceiverList(); }
    }
    function setPhase(p) { phase=p; since=System.getTimer(); }
    function begin() {
        if (stopping || registered || attempts>=3) { return; }
        attempts++;
        setPhase("Init");
        try {
            if (universal()) {
                var saved=Toybox.Application.Storage.getValue("receiver83");
                if (receivers.accepts(saved)) { receivers.saved=saved; }
                offlineSince=System.getTimer();
            }
            requestProfile();
        } catch (e) { registrationFailed(); }
    }
    function registrationFailed() {
        setPhase(attempts>=3 ? "Reload BLE" : "Config");
    }
    function requestProfile() {
        Ble.setDelegate(self);
        Ble.registerProfile({:uuid=>SERVICE, :characteristics=>[
            {:uuid=>STATUS,:descriptors=>[Ble.cccdUuid()]},
            {:uuid=>DATA,:descriptors=>[Ble.cccdUuid()]}]});
    }
    function onProfileRegister(uuid as Uuid, status as Status) as Void {
        if (stopping || registered || !uuid.equals(SERVICE)) { return; }
        registered=status==Ble.STATUS_SUCCESS;
        if (registered) { scan(); } else if (phase.equals("Init")) { registrationFailed(); }
    }
    function scan() {
        try {
            if (universal()) { receivers.clearRows(); }
            setPhase("Scan");
            Ble.setScanState(Ble.SCAN_STATE_SCANNING);
        } catch (e) { setPhase("Retry"); }
    }
    function drop(reason) {
        if (universal() && offlineSince==null) { offlineSince=System.getTimer(); }
        var old=device;
        device=null;
        resubscribed=false;
        frames.reset();
        history.matched=null;
        setPhase(reason);
        try { Ble.setScanState(Ble.SCAN_STATE_OFF); } catch (e) {}
        if (old!=null) { try { Ble.unpairDevice(old); } catch (e) {} }
    }
    function stop() { stopping=true; drop("Off"); }
    function poll(now) {
        frames.tick(now);
        if (!frames.validNow) { history.matched=null; }
        var elapsed=now-since;
        if (stopping) { return; }
        if (!registered) {
            if (phase.equals("Init") && elapsed>=15000) { registrationFailed(); }
            else if (phase.equals("Config") && elapsed>=3000*attempts) { begin(); }
            return;
        }
        if (phase.equals("Reconnect")) {
            if (elapsed>=30000) { drop("Retry"); }
        } else if (phase.equals("Bond")) {
            if (elapsed>=60000) { drop("PIN"); }
        } else if (phase.equals("PIN")) {
            if (elapsed>=30000) { scan(); }
        } else if (phase.equals("Retry") || phase.equals("Wrong")) {
            if (elapsed>=3000) { scan(); }
        } else if (phase.equals("Scan")) {
            if (universal()) {
                var name=receivers.candidate(now);
                if (name!=null) { choose(name,now); return; }
            }
            if (elapsed>30000 && (!universal() || receivers.rows.size()==0)) { drop("Retry"); }
        } else if (phase.equals("Stream")) {
            var t=frames.arrival==null ? since : frames.arrival;
            if (now-t>8000) {
                if ((!secure() && !universal()) || resubscribed) { drop("Retry"); return; }
                resubscribed=true;
                frames.reset();
                history.matched=null;
                // Rewriting an already-enabled CCC may not generate a status notification.
                readStatus();
            }
        } else if (elapsed>15000) { drop("Retry"); }
    }
    function choose(name,now) {
        if (!phase.equals("Scan")) { return; }
        var row=receivers.findRow(name,now);
        if (row==null) { return; }
        receivers.selected=name;
        try {
            setPhase("Pair");
            Ble.setScanState(Ble.SCAN_STATE_OFF);
            device=Ble.pairDevice((row as Array)[3]);
            receivers.clearRows();
            if (device==null) { drop("Retry"); }
        } catch(e) { drop("Retry"); }
    }
    function onScanResults(results as Iterator) as Void {
        if (!phase.equals("Scan")) { return; }
        try {
            for (var r=results.next(); r!=null; r=results.next()) {
                if (!(r instanceof ScanResult)) { continue; }
                if (!acceptsName(r.getDeviceName())) { continue; }
                var it=r.getServiceUuids();
                for (var u=it.next(); u!=null; u=it.next()) {
                    if (SERVICE.equals(u)) {
                        if (universal()) {
                            receivers.observe(r.getDeviceName(),System.getTimer(),r.getRssi(),r);
                            break;
                        }
                        setPhase("Pair");
                        Ble.setScanState(Ble.SCAN_STATE_OFF);
                        device=Ble.pairDevice(r);
                        if (device==null) { drop("Retry"); }
                        return;
                    }
                }
            }
        } catch (e) { drop("Retry"); }
    }
    function onConnectedStateChanged(d as Device, state as Ble.ConnectionState) as Void {
        // The API may return another wrapper for the single paired peripheral.
        if (device==null) { return; }
        if (state!=Ble.CONNECTION_STATE_CONNECTED && device.isConnected()) { return; }
        if (state!=Ble.CONNECTION_STATE_CONNECTED) {
            if ((secure() || universal()) && phase.equals("Reconnect")) { return; }
            if ((secure() || universal()) && !phase.equals("Pair") && !phase.equals("Bond")) {
                // Keep the paired handle while Garmin attempts native reconnection.
                frames.reset();
                history.matched=null;
                resubscribed=false;
                if (universal()) { offlineSince=System.getTimer(); }
                setPhase("Reconnect");
            } else { drop(phase.equals("Bond") ? "PIN" : "Retry"); }
            return;
        }
        if (secure()) {
            if (!phase.equals("Pair") && !phase.equals("Reconnect")) { return; }
            setPhase("Bond");
            try {
                if (!(device has :requestBond) || !(device has :isBonded)) { drop("PIN"); return; }
                if (!device.isBonded()) { device.requestBond(); }
            } catch(e) { drop("PIN"); }
            return;
        }
        readStatus();
    }
    function onEncryptionStatus(d as Device, status as Ble.Status) as Void {
        if (stopping || device==null || !phase.equals("Bond") ||
            !d.isConnected() || !device.isConnected()) { return; }
        if (status!=Ble.STATUS_SUCCESS) { drop("PIN"); return; }
        readStatus();
    }
    function readStatus() {
        try {
            setPhase("Read");
            device.getService(SERVICE).getCharacteristic(STATUS).requestRead();
        } catch (e) { drop("Retry"); }
    }
    function current(c) {
        return device!=null && device.isConnected() && SERVICE.equals(c.getService().getUuid()) &&
            c.getService().getDevice().isConnected();
    }
    function subscribe(uuid) {
        var c=device.getService(SERVICE).getCharacteristic(uuid);
        c.getDescriptor(Ble.cccdUuid()).requestWrite([1,0]b);
    }
    function verifyStatus(value) {
        var previous=frames.sid;
        if (!frames.acceptStatus(value,TARGET)) { history.matched=null; return false; }
        if (previous!=frames.sid) { history.matched=null; }
        return true;
    }
    function onCharacteristicRead(c as Characteristic, status as Status, value as ByteArray?) as Void {
        if (!current(c) || !phase.equals("Read") || !STATUS.equals(c.getUuid())) { return; }
        statusRead(status==Ble.STATUS_SUCCESS,value);
    }
    function statusRead(success,value) {
        if (!success || !verifyStatus(value) || (universal() && frames.version!=receiverVersion)) {
            drop("Wrong"); return;
        }
        try { setPhase("Status"); subscribe(STATUS); } catch (e) { drop("Retry"); }
    }
    function onDescriptorWrite(desc as Descriptor, status as Status) as Void {
        var c=desc.getCharacteristic();
        if (!current(c)) { return; }
        subscribed(c.getUuid(),status==Ble.STATUS_SUCCESS);
    }
    function subscribed(uuid,success) {
        if (!success) { drop("Retry"); return; }
        if (phase.equals("Status") && STATUS.equals(uuid)) {
            try { setPhase("Notify"); subscribe(DATA); } catch (e) { drop("Retry"); }
        } else if (phase.equals("Notify") && DATA.equals(uuid)) {
            setPhase("Stream"); reconnects++;
        }
    }
    function receivePacket(value as ByteArray, now) {
        // A complete notification group can arrive between compute and paint.
        if (frames.push(value,now)) {
            resubscribed=false;
            history.match(frames);
            if (universal() && receivers.selected!=null && frames.usable(now)) {
                offlineSince=null;
                receivers.manual=false;
                if (!receivers.selected.equals(receivers.saved)) {
                    receivers.saved=receivers.selected;
                    if (remember) {
                        try { Toybox.Application.Storage.setValue("receiver83",receivers.saved); }
                        catch(e) { System.println("Receiver preference not saved"); }
                    }
                }
            }
        }
    }
    function onCharacteristicChanged(c as Characteristic, value as ByteArray) as Void {
        if (!current(c)) { return; }
        if ((secure() || universal()) && !phase.equals("Stream") && !phase.equals("Notify") && !phase.equals("Status")) { return; }
        if (STATUS.equals(c.getUuid())) {
            if (!verifyStatus(value)) { drop("Wrong"); }
        } else if (phase.equals("Stream") && DATA.equals(c.getUuid())) {
            receivePacket(value,System.getTimer());
        }
    }
}
