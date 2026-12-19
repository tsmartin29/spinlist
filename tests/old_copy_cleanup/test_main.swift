import Foundation
let T = CommandLine.arguments[1]
let fm = FileManager.default
try? fm.removeItem(atPath: T); try! fm.createDirectory(atPath: T, withIntermediateDirectories: true)
func mkapp(_ p: String, _ id: String, _ v: String) {
  try! fm.createDirectory(atPath: p + "/Contents", withIntermediateDirectories: true)
  (["CFBundleIdentifier": id, "CFBundleShortVersionString": v] as NSDictionary).write(toFile: p + "/Contents/Info.plist", atomically: true)
}
let A = T + "/Applications", HA = T + "/home/Applications", DL = T + "/home/Downloads"
for d in [A, HA, DL] { try! fm.createDirectory(atPath: d, withIntermediateDirectories: true) }
mkapp(A + "/SpinList.app", spinlistBundleID, "1.0.6")            // running
mkapp(A + "/SpinList 2.app", spinlistBundleID, "1.0.5")          // older dup -> trash
mkapp(HA + "/SpinList.app", spinlistBundleID, "1.0.3")           // older elsewhere -> trash
mkapp(A + "/SpinList Beta.app", spinlistBundleID, "1.1.0")       // newer -> keep
mkapp(A + "/SpinList Console.app", "com.businesskit.spinlist", "1.0")  // not ours -> keep
mkapp(A + "/Other.app", "com.other", "0.1")                      // not ours -> keep
mkapp(DL + "/SpinList.app", spinlistBundleID, "1.0.6")           // same-version dup but Downloads not an app dir -> keep
for n in ["SpinList-1.0.3-arm64.dmg", "SpinList-1.0.6-intel-1728550000.dmg", "SpinList-1.0.6-arm64.dmg"] { fm.createFile(atPath: DL + "/" + n, contents: Data()) } // trash
for n in ["SpinList-1.1.0-arm64.dmg", "SpinList-notes.dmg", "MySpinList-1.0.3-arm64.dmg", "SpinList-1.0.3-arm64.dmg.sha256", "ClubOrgan-0.2.2.dmg"] { fm.createFile(atPath: DL + "/" + n, contents: Data()) } // keep
let got = Set(oldCopies(runningApp: A + "/SpinList.app", runningVersion: "1.0.6", appDirs: [A, HA], dmgDirs: [DL]).map { $0.replacingOccurrences(of: URL(fileURLWithPath: T).resolvingSymlinksInPath().path, with: "").replacingOccurrences(of: T, with: "") })
let want: Set = ["/Applications/SpinList 2.app", "/home/Applications/SpinList.app", "/home/Downloads/SpinList-1.0.3-arm64.dmg", "/home/Downloads/SpinList-1.0.6-intel-1728550000.dmg", "/home/Downloads/SpinList-1.0.6-arm64.dmg"]
print(got == want ? "PASS selection" : "FAIL\n got \(got.sorted())\n want \(want.sorted())")
print(oldCopies(runningApp: "/Volumes/SpinList 1.0.6/SpinList.app", runningVersion: "1.0.6", appDirs: [A, HA], dmgDirs: [DL]).isEmpty ? "PASS dmg-run does nothing" : "FAIL dmg-run")
print(oldCopies(runningApp: "/private/var/folders/x/AppTranslocation/y/d/SpinList.app", runningVersion: "1.0.6", appDirs: [A, HA], dmgDirs: [DL]).isEmpty ? "PASS translocated does nothing" : "FAIL translocated")
print(oldCopies(runningApp: A + "/SpinList.app", runningVersion: "garbage", appDirs: [A, HA], dmgDirs: [DL]).isEmpty ? "PASS bad version does nothing" : "FAIL bad version")
print(versionAtMost("1.0.10", "1.0.9") == false && versionAtMost("1.0", "1.0.0") && versionAtMost("1.0.9", "1.0.10") ? "PASS version compare" : "FAIL version compare")
