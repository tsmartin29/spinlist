// SpinListBeats: runs SpinList's beat-tracking network (Beat This! "final0", MIT, JKU Linz) through Core ML for the Python analysis.
// Protocol, binary, on stdin/stdout: each request is 1500 x 128 float32 log-mel frames (768,000 bytes); each reply is 1500 float32
// beat logits followed by 1500 float32 downbeat logits (12,000 bytes). The helper keeps the model loaded and answers until stdin closes.
// Build: swiftc -O SpinListBeats.swift -o SpinListBeats -framework CoreML -framework Foundation
// The model ships as SpinListBeats.mlpackage in ../Resources (or next to the executable; SPINLIST_BEATS_MODEL overrides). Core ML compiles
// it once into ~/Library/Caches/SpinList/SpinListBeats-<size>.mlmodelc (about a second) and loads the compiled copy from then on.
import CoreML
import Foundation

let frames = 1500, bands = 128
let inBytes = frames * bands * 4
let outFloats = 2 * frames

func modelURL() -> URL? {
    let env = ProcessInfo.processInfo.environment
    if let p = env["SPINLIST_BEATS_MODEL"], FileManager.default.fileExists(atPath: p) { return URL(fileURLWithPath: p) }
    let exe = URL(fileURLWithPath: CommandLine.arguments[0]).resolvingSymlinksInPath().deletingLastPathComponent()
    for c in [exe.appendingPathComponent("SpinListBeats.mlmodelc"), exe.appendingPathComponent("SpinListBeats.mlpackage"),
              exe.deletingLastPathComponent().appendingPathComponent("Resources/SpinListBeats.mlmodelc"),
              exe.deletingLastPathComponent().appendingPathComponent("Resources/SpinListBeats.mlpackage")] {
        if FileManager.default.fileExists(atPath: c.path) { return c }
    }
    return nil
}

func compiledURL(_ url: URL) -> URL {
    if url.pathExtension == "mlmodelc" { return url }
    let fm = FileManager.default
    let size = (try? fm.allocatedSizeOfDirectory(at: url)) ?? 0
    let cache = fm.urls(for: .cachesDirectory, in: .userDomainMask)[0].appendingPathComponent("SpinList")
    let dst = cache.appendingPathComponent("SpinListBeats-\(size).mlmodelc")
    if fm.fileExists(atPath: dst.path) { return dst }
    try? fm.createDirectory(at: cache, withIntermediateDirectories: true)
    guard let tmp = try? MLModel.compileModel(at: url) else { fail("SpinListBeats: cannot compile model") }
    try? fm.removeItem(at: dst)
    do { try fm.moveItem(at: tmp, to: dst) } catch { return tmp }
    return dst
}

extension FileManager {
    func allocatedSizeOfDirectory(at url: URL) throws -> Int {
        var total = 0
        if let e = enumerator(at: url, includingPropertiesForKeys: [.fileSizeKey]) {
            for case let f as URL in e { total += (try? f.resourceValues(forKeys: [.fileSizeKey]).fileSize) ?? 0 }
        }
        return total
    }
}

func fail(_ msg: String) -> Never {
    FileHandle.standardError.write((msg + "\n").data(using: .utf8)!)
    exit(2)
}

guard let url = modelURL() else { fail("SpinListBeats: model not found") }
let config = MLModelConfiguration()
config.computeUnits = .all
let model: MLModel
do { model = try MLModel(contentsOf: compiledURL(url), configuration: config) } catch { fail("SpinListBeats: cannot load model: \(error)") }
guard let input = try? MLMultiArray(shape: [1, NSNumber(value: frames), NSNumber(value: bands)], dataType: .float32) else { fail("SpinListBeats: no input array") }
let inName = model.modelDescription.inputDescriptionsByName.keys.first ?? "spect"
// the downbeat output is named "downbeat"; the beat output is "beat" or an unnamed "var_NNNN" (Core ML conversion), so choose by name, not by sort order
let allOut = model.modelDescription.outputDescriptionsByName.keys.sorted()
let outNames = allOut.filter { $0 != "downbeat" } + allOut.filter { $0 == "downbeat" }

let stdin = FileHandle.standardInput
let stdout = FileHandle.standardOutput
var out = [Float](repeating: 0, count: outFloats)
while true {
    var buf = Data()
    while buf.count < inBytes {
        let d = stdin.readData(ofLength: inBytes - buf.count)
        if d.isEmpty { break }
        buf.append(d)
    }
    if buf.count < inBytes { break }                                   // stdin closed: done
    buf.withUnsafeBytes { raw in
        let src = raw.bindMemory(to: Float.self)
        let dst = input.dataPointer.bindMemory(to: Float.self, capacity: frames * bands)
        for i in 0..<(frames * bands) { dst[i] = src[i] }
    }
    let provider: MLFeatureProvider
    do { provider = try MLDictionaryFeatureProvider(dictionary: [inName: MLFeatureValue(multiArray: input)]) } catch { fail("SpinListBeats: input: \(error)") }
    let result: MLFeatureProvider
    do { result = try model.prediction(from: provider) } catch { fail("SpinListBeats: prediction: \(error)") }
    for (j, name) in outNames.prefix(2).enumerated() {
        guard let arr = result.featureValue(for: name)?.multiArrayValue else { fail("SpinListBeats: output \(name) missing") }
        let p = arr.dataPointer.bindMemory(to: Float.self, capacity: frames)
        if arr.dataType == .float32 {
            for i in 0..<frames { out[j * frames + i] = p[i] }
        } else {
            for i in 0..<frames { out[j * frames + i] = arr[i].floatValue }
        }
    }
    out.withUnsafeBufferPointer { stdout.write(Data(buffer: $0)) }
}
exit(0)
