// PacketPup - Wi-Fi sensor (CoreWLAN + Location so SSID/BSSID are not redacted). MIT licence.

import CoreLocation
import CoreWLAN
import Foundation

// MARK: - Wi-Fi sensor

final class WiFiSensor: NSObject, CLLocationManagerDelegate {
    let client = CWWiFiClient.shared()
    let lm = CLLocationManager()
    let q = DispatchQueue(label: "packetpup.wifi")
    var networks: [[String: Any]] = []
    var scanTs: Double = 0
    var lastScanAttempt: Double = 0
    var lastError: String?
    var onAuth: (() -> Void)?

    var authRaw: Int32 { lm.authorizationStatus.rawValue }
    // 3 = authorizedAlways, 4 = authorizedWhenInUse
    var authorized: Bool { authRaw == 3 || authRaw == 4 }

    func start() {
        lm.delegate = self
        if authRaw == 0 { lm.requestWhenInUseAuthorization() }
        Timer.scheduledTimer(withTimeInterval: 15, repeats: true) { [weak self] _ in self?.tick(force: false) }
        Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { [weak self] _ in
            if FileManager.default.fileExists(atPath: Paths.scanRequest.path) {
                try? FileManager.default.removeItem(at: Paths.scanRequest)
                self?.tick(force: true)
            }
        }
        tick(force: true)
    }

    func requestAuth() { lm.requestWhenInUseAuthorization() }

    var authText: String {
        switch authRaw {
        case 3, 4: return "Allowed"
        case 2: return "Denied: open System Settings > Privacy & Security > Location Services"
        case 1: return "Restricted by the system"
        default: return "Not asked yet"
        }
    }

    func locationManagerDidChangeAuthorization(_ manager: CLLocationManager) {
        tick(force: true)
        DispatchQueue.main.async { self.onAuth?() }
    }

    func locationManager(_ manager: CLLocationManager, didFailWithError error: Error) {}

    func tick(force: Bool) {
        q.async { [weak self] in
            guard let self = self else { return }
            let now = Date().timeIntervalSince1970
            let walking = ((readJSON(Paths.walk)?["until"] as? Double) ?? 0) > now
            let interval: Double = walking ? 20 : 120
            if force || now - self.lastScanAttempt >= interval { self.scan() }
            self.writeLive()
        }
    }

    static func band(_ b: CWChannelBand) -> Any {
        switch b {
        case .band2GHz: return "2.4"
        case .band5GHz: return "5"
        case .band6GHz: return "6"
        default: return NSNull()
        }
    }

    static func width(_ w: CWChannelWidth) -> Any {
        switch w {
        case .width20MHz: return 20
        case .width40MHz: return 40
        case .width80MHz: return 80
        case .width160MHz: return 160
        default: return NSNull()
        }
    }

    static func phy(_ m: CWPHYMode) -> String {
        switch m {
        case .mode11a: return "802.11a"
        case .mode11b: return "802.11b"
        case .mode11g: return "802.11g"
        case .mode11n: return "802.11n"
        case .mode11ac: return "802.11ac"
        case .mode11ax: return "802.11ax"
        default: return "other(\(m.rawValue))"
        }
    }

    func scan() {
        lastScanAttempt = Date().timeIntervalSince1970
        guard let iface = client.interface() else { lastError = "no Wi-Fi interface"; return }
        do {
            let found = try iface.scanForNetworks(withSSID: nil)
            networks = found.map { n in
                var d: [String: Any] = ["rssi": n.rssiValue, "noise": n.noiseMeasurement == 0 ? NSNull() : n.noiseMeasurement as Any,
                                        "ssid": n.ssid ?? NSNull(), "bssid": n.bssid ?? NSNull(),
                                        "beacon_ms": n.beaconInterval]
                if let ie = n.informationElementData, !ie.isEmpty { d["ie"] = ie.base64EncodedString() }  // AP load, roaming, security
                if let ch = n.wlanChannel {
                    d["channel"] = ch.channelNumber
                    d["band"] = WiFiSensor.band(ch.channelBand)
                    d["width"] = WiFiSensor.width(ch.channelWidth)
                }
                return d
            }
            scanTs = Date().timeIntervalSince1970
            lastError = nil
        } catch {
            lastError = "scan failed: \(error.localizedDescription)"
        }
    }

    func writeLive() {
        let now = Date().timeIntervalSince1970
        var d: [String: Any] = ["ts": now, "auth_status": Int(authRaw), "app": "\(appName).app \(appVersion)",
                                "scan_ts": scanTs, "networks": networks]
        if let e = lastError { d["error"] = e }
        guard let iface = client.interface() else {
            d["connected"] = false
            d["location_ok"] = authorized
            writeJSON(d, Paths.live)
            return
        }
        let ch = iface.wlanChannel()
        let rssi = iface.rssiValue()
        let connected = ch != nil && rssi != 0
        let ssid = iface.ssid()
        d["interface"] = iface.interfaceName ?? "en0"
        d["power_on"] = iface.powerOn()
        d["connected"] = connected
        d["location_ok"] = authorized || ssid != nil
        if connected, let ch = ch {
            d["ssid"] = ssid ?? NSNull()
            d["bssid"] = iface.bssid() ?? NSNull()
            d["rssi"] = rssi
            d["noise"] = iface.noiseMeasurement()
            d["channel"] = ch.channelNumber
            d["band"] = WiFiSensor.band(ch.channelBand)
            d["width"] = WiFiSensor.width(ch.channelWidth)
            d["tx_rate"] = iface.transmitRate()
            d["tx_power_mw"] = iface.transmitPower()
            d["phy"] = WiFiSensor.phy(iface.activePHYMode())
        }
        writeJSON(d, Paths.live)
    }
}

