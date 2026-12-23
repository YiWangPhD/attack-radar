import Toybox.BluetoothLowEnergy;
import Toybox.Lang;
import Toybox.System;
using Toybox.BluetoothLowEnergy as Ble;

class Link extends BluetoothLowEnergy.BleDelegate {
    const SERVICE=Ble.longToUuid(0x2fe89324f44c49d1L,0x9a7db84970d97812L);
    const STATUS=Ble.longToUuid(0x2fe89325f44c49d1L,0x9a7db84970d97812L);
    const DATA=Ble.longToUuid(0x2fe89326f44c49d1L,0x9a7db84970d97812L);
    const TARGET=0x41520301;
    var frames=new Frames(), device=null, phase="Off", since=0, reconnects=0;
    var history=new LocalHistory();
    var registered=false, stopping=false;
    function initialize() { BleDelegate.initialize(); }
    function setPhase(p) { phase=p; since=System.getTimer(); }
    function begin() {
        try {
            setPhase("Init");
            Ble.setDelegate(self);
            Ble.registerProfile({:uuid=>SERVICE, :characteristics=>[
                {:uuid=>STATUS,:descriptors=>[Ble.cccdUuid()]},
                {:uuid=>DATA,:descriptors=>[Ble.cccdUuid()]}]});
        } catch (e) { setPhase("Config"); }
    }
    function onProfileRegister(uuid as Uuid, status as Status) as Void {
        if (stopping || !uuid.equals(SERVICE)) { return; }
        registered=status==Ble.STATUS_SUCCESS;
        if (registered) { scan(); } else { setPhase("Config"); }
    }
    function scan() {
        try {
            setPhase("Scan");
            Ble.setScanState(Ble.SCAN_STATE_SCANNING);
        } catch (e) { setPhase("Retry"); }
    }
    function drop(reason) {
        var old=device;
        device=null;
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
        if (stopping || !registered) { return; }
        if (phase.equals("Retry") || phase.equals("Wrong")) {
            if (elapsed>=3000) { scan(); }
        } else if (phase.equals("Scan")) {
            if (elapsed>30000) { drop("Retry"); }
        } else if (phase.equals("Stream")) {
            var t=frames.arrival==null ? since : frames.arrival;
            if (now-t>8000) { drop("Retry"); }
        } else if (elapsed>15000) { drop("Retry"); }
    }
    function onScanResults(results as Iterator) as Void {
        if (!phase.equals("Scan")) { return; }
        try {
            for (var r=results.next(); r!=null; r=results.next()) {
                if (!(r instanceof ScanResult)) { continue; }
                if (IS_M5) {
                    var name=r.getDeviceName();
                    if (name!=null && !name.equals("") && !name.equals("AR-M5")) { continue; }
                }
                var it=r.getServiceUuids();
                for (var u=it.next(); u!=null; u=it.next()) {
                    if (SERVICE.equals(u)) {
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
        if (state!=Ble.CONNECTION_STATE_CONNECTED) { drop("Retry"); return; }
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
        if (status!=Ble.STATUS_SUCCESS || !verifyStatus(value)) {
            drop("Wrong"); return;
        }
        try { setPhase("Status"); subscribe(STATUS); } catch (e) { drop("Retry"); }
    }
    function onDescriptorWrite(desc as Descriptor, status as Status) as Void {
        var c=desc.getCharacteristic();
        if (!current(c)) { return; }
        if (status!=Ble.STATUS_SUCCESS) { drop("Retry"); return; }
        if (phase.equals("Status") && STATUS.equals(c.getUuid())) {
            try { setPhase("Notify"); subscribe(DATA); } catch (e) { drop("Retry"); }
        } else if (phase.equals("Notify") && DATA.equals(c.getUuid())) {
            setPhase("Stream"); reconnects++;
        }
    }
    function receivePacket(value as ByteArray, now) {
        // A complete notification group can arrive between compute and paint.
        if (frames.push(value,now)) { history.match(frames); }
    }
    function onCharacteristicChanged(c as Characteristic, value as ByteArray) as Void {
        if (!current(c)) { return; }
        if (STATUS.equals(c.getUuid())) {
            if (!verifyStatus(value)) { drop("Wrong"); }
        } else if (phase.equals("Stream") && DATA.equals(c.getUuid())) {
            receivePacket(value,System.getTimer());
        }
    }
}
