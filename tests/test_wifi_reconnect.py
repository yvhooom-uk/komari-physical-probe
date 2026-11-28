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
  cfgWifi[0] = {"Home", "home-pass"}; cfgWifi[1] = {"Phone", "phone-pass"};
  wifiAttempt = -1; wifiAttemptAt = 0; priorityCheckAt = 0;
}
void connect(const char *ssid) { WiFi.connected = true; WiFi.current = ssid; }
int main() {
  reset();
  assert(maintainWifi() && WiFi.attempts.back() == "Home");
  now = 19999; maintainWifi(); assert(WiFi.attempts.size() == 1);
  now = 20000; maintainWifi(); assert(WiFi.attempts.back() == "Phone");
  connect("Phone"); maintainWifi();
  now += PRIORITY_CHECK_MS - 1; maintainWifi(); assert(WiFi.attempts.size() == 2);
  ++now; maintainWifi(); assert(WiFi.attempts.back() == "Home" && !WiFi.connected);
  // No scan result is required, even when the driver would reject scans.
  assert(WiFi.scanStarts == 0);
  now += 19999; maintainWifi(); assert(WiFi.attempts.size() == 3);
  ++now; maintainWifi(); assert(WiFi.attempts.back() == "Phone");
  connect("Phone"); maintainWifi();
  now += PRIORITY_CHECK_MS - 1; maintainWifi(); assert(WiFi.attempts.size() == 4);
  ++now; maintainWifi(); assert(WiFi.attempts.back() == "Home");
  connect("Home"); maintainWifi();
  now += PRIORITY_CHECK_MS * 3; maintainWifi(); assert(WiFi.attempts.size() == 5);
  // Dropping a backup immediately restarts with primary, without waiting five minutes.
  reset(); connect("Phone"); maintainWifi();
  now = 100; WiFi.connected = false; maintainWifi();
  assert(WiFi.attempts.back() == "Home");
  now += 20000; maintainWifi(); assert(WiFi.attempts.back() == "Phone");
  now += 20000; assert(!maintainWifi());
  // A missing optional hotspot is skipped.
  reset(); cfgWifi[1] = {}; maintainWifi();
  now = 20000; assert(!maintainWifi());
  // Unsigned subtraction works across millis() wrap.
  reset(); connect("Phone");
  priorityCheckAt = UINT32_MAX - 1000; now = priorityCheckAt + PRIORITY_CHECK_MS - 1;
  maintainWifi(); assert(WiFi.attempts.empty());
  ++now; maintainWifi(); assert(WiFi.attempts.back() == "Home");
  // Old connected events must not complete an attempt to another SSID.
  reset(); wifiAttempt = 0; connect("Phone"); now = 100;
  maintainWifi(); assert(wifiAttempt == 0);
  // Screen-off skips maintainWifi; the first awake call handles an overdue check.
  reset(); connect("Phone"); maintainWifi();
  now = PRIORITY_CHECK_MS + 60000; assert(WiFi.attempts.empty());
  maintainWifi(); assert(WiFi.attempts.back() == "Home");
  std::cout << "WiFi ordered fallback, direct five-minute failback, recovery and wrap tests passed\\n";
}
'''
with tempfile.TemporaryDirectory() as directory:
    path = Path(directory)
    (path / "wifi.cpp").write_text(harness + logic + cases)
    subprocess.run(["g++", "-std=c++11", "-Wall", "-Wextra", "-Werror",
                    str(path / "wifi.cpp"), "-o", str(path / "wifi-test")], check=True)
    subprocess.run([str(path / "wifi-test")], check=True)
