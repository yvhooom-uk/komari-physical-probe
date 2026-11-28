"""Compile the firmware's WiFi state machine against a simulated WiFi driver."""
from pathlib import Path
import subprocess
import tempfile

source = Path("src/main.cpp").read_text()
start = source.index("// 只由主循环管理连接")
end = source.index("// ---------------- 入口 ----------------", start)
logic = source[start:end]
harness = r'''
#include <cassert>
#include <cstdint>
#include <string>
#include <vector>
#include <iostream>
struct String : std::string {
  using std::string::string;
  using std::string::operator=;
  bool isEmpty() const { return empty(); }
};
struct WifiProfile { String ssid, pass; };
WifiProfile cfgWifi[2] = {{"Home", "home-pass"}, {"Phone", "phone-pass"}};
uint32_t now = 0;
uint32_t millis() { return now; }
const int WL_CONNECTED = 3, WIFI_SCAN_RUNNING = -1, WIFI_SCAN_FAILED = -2;
struct FakeWiFi {
  bool connected = false;
  String current;
  std::vector<String> attempts, results;
  int scanResult = WIFI_SCAN_RUNNING, scanStarts = 0, scanDeletes = 0, scanStops = 0;
  int status() { return connected ? WL_CONNECTED : 0; }
  String SSID() { return current; }
  String SSID(int i) { return results.at(i); }
  void disconnect() { connected = false; }
  void begin(const char *ssid, const char *) { attempts.push_back(ssid); }
  int scanNetworks(bool async, bool hidden, bool passive, uint32_t dwell, int channel, const char *ssid) {
    assert(async && !hidden && !passive && dwell == 120 && channel == 0);
    assert(std::string(ssid) == "Home");
    ++scanStarts;
    return scanResult;
  }
  int scanComplete() { return scanResult; }
  void scanDelete() { ++scanDeletes; }
} WiFi;
void esp_wifi_scan_stop() { ++WiFi.scanStops; }
'''
cases = r'''
void reset() {
  now = 0; WiFi = FakeWiFi{};
  wifiAttempt = -1; wifiAttemptAt = 0; priorityCheckAt = 0; priorityScanRunning = false;
}
void connect(const char *ssid) { WiFi.connected = true; WiFi.current = ssid; }
int main() {
  reset();
  assert(maintainWifi() && WiFi.attempts.back() == "Home");
  now = 19999; maintainWifi(); assert(WiFi.attempts.size() == 1);
  now = 20000; maintainWifi(); assert(WiFi.attempts.back() == "Phone");
  connect("Phone"); maintainWifi();
  now += PRIORITY_CHECK_MS - 1; maintainWifi(); assert(WiFi.scanStarts == 0);
  ++now; maintainWifi(); assert(WiFi.scanStarts == 1 && WiFi.connected);
  maintainWifi(); assert(WiFi.scanStarts == 1 && WiFi.connected);
  WiFi.results = {"Home"}; WiFi.scanResult = 1;
  maintainWifi(); assert(WiFi.attempts.back() == "Home" && !WiFi.connected);
  // Failed return to primary restores the backup and starts a fresh five-minute interval.
  now += 20000; maintainWifi(); assert(WiFi.attempts.back() == "Phone");
  connect("Phone"); maintainWifi();
  now += PRIORITY_CHECK_MS - 1; maintainWifi(); assert(WiFi.scanStarts == 1);
  ++now; WiFi.scanResult = WIFI_SCAN_RUNNING; maintainWifi();
  WiFi.results = {"Home"}; WiFi.scanResult = 1; maintainWifi();
  connect("Home"); maintainWifi();
  now += PRIORITY_CHECK_MS * 2; maintainWifi(); assert(WiFi.scanStarts == 2);

  reset(); connect("Phone");
  now = PRIORITY_CHECK_MS; maintainWifi();
  WiFi.scanResult = 0; maintainWifi();
  assert(WiFi.connected && WiFi.attempts.empty() && !priorityScanRunning);
  now += PRIORITY_CHECK_MS; WiFi.scanResult = WIFI_SCAN_FAILED; maintainWifi();
  assert(WiFi.connected && !priorityScanRunning);
  now += PRIORITY_CHECK_MS; WiFi.scanResult = WIFI_SCAN_RUNNING; maintainWifi();
  stopPriorityScan(); // Used when entering screen-off mode.
  assert(!priorityScanRunning && WiFi.scanStops == 1);
  maintainWifi(); assert(WiFi.scanStarts == 3);
  // A dropped backup restarts at the primary, cancelling a pending scan.
  now += PRIORITY_CHECK_MS; maintainWifi(); WiFi.connected = false; maintainWifi();
  assert(WiFi.attempts.back() == "Home" && !priorityScanRunning);

  reset(); connect("Phone");
  priorityCheckAt = UINT32_MAX - 1000; now = priorityCheckAt + PRIORITY_CHECK_MS - 1;
  maintainWifi(); assert(WiFi.scanStarts == 0);
  ++now; maintainWifi(); assert(WiFi.scanStarts == 1);
  // Old connected events after switching must not finish an attempt to another SSID.
  reset(); wifiAttempt = 0; connect("Phone"); now = 100;
  maintainWifi(); assert(wifiAttempt == 0);
  std::cout << "WiFi fallback, five-minute failback, retry, scan cancellation and timer-wrap tests passed\n";
}
'''
with tempfile.TemporaryDirectory() as directory:
    path = Path(directory)
    (path / "wifi.cpp").write_text(harness + logic + cases)
    subprocess.run(["g++", "-std=c++11", "-Wall", "-Wextra", "-Werror",
                    str(path / "wifi.cpp"), "-o", str(path / "wifi-test")], check=True)
    subprocess.run([str(path / "wifi-test")], check=True)
