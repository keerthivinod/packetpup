// PacketPup - push-to-talk speech recognition (on-device when available). MIT licence.

import AVFoundation
import Foundation
import Speech

// MARK: - Speech (push to talk, on-device when available)

final class Listener {
    private let engine = AVAudioEngine()
    private var request: SFSpeechAudioBufferRecognitionRequest?
    private var task: SFSpeechRecognitionTask?
    private var recognizer: SFSpeechRecognizer?
    private var silence: Timer?
    private var maxTimer: Timer?
    private var text = ""
    private var done = true
    var active: Bool { !done }
    var onPartial: ((String) -> Void)?
    var onFinal: ((String) -> Void)?

    func permissions(_ cb: @escaping (Bool, String) -> Void) {
        SFSpeechRecognizer.requestAuthorization { s in
            guard s == .authorized else {
                DispatchQueue.main.async { cb(false, "Speech Recognition is off. Turn it on in System Settings > Privacy & Security > Speech Recognition.") }
                return
            }
            AVCaptureDevice.requestAccess(for: .audio) { ok in
                DispatchQueue.main.async { cb(ok, ok ? "" : "Microphone permission is off. System Settings > Privacy & Security > Microphone.") }
            }
        }
    }

    func start(locale: String) -> String? {
        let r = SFSpeechRecognizer(locale: Locale(identifier: locale)) ?? SFSpeechRecognizer()
        guard let rec = r, rec.isAvailable else { return "Speech recognizer not available for \(locale)." }
        recognizer = rec
        let req = SFSpeechAudioBufferRecognitionRequest()
        req.shouldReportPartialResults = true
        if rec.supportsOnDeviceRecognition { req.requiresOnDeviceRecognition = true }
        request = req
        text = ""
        done = false
        let input = engine.inputNode
        input.removeTap(onBus: 0)
        input.installTap(onBus: 0, bufferSize: 1024, format: input.outputFormat(forBus: 0)) { buf, _ in req.append(buf) }
        engine.prepare()
        do { try engine.start() } catch {
            done = true
            return "Microphone failed to start: \(error.localizedDescription)"
        }
        task = rec.recognitionTask(with: req) { [weak self] result, error in
            guard let self = self else { return }
            if let result = result {
                DispatchQueue.main.async {
                    self.text = result.bestTranscription.formattedString
                    self.onPartial?(self.text)
                    self.armSilence(1.6)
                    if result.isFinal { self.finish() }
                }
            } else if error != nil {
                DispatchQueue.main.async { self.finish() }
            }
        }
        armSilence(5)
        maxTimer = Timer.scheduledTimer(withTimeInterval: 12, repeats: false) { [weak self] _ in self?.stop() }
        return nil
    }

    private func armSilence(_ s: Double) {
        silence?.invalidate()
        silence = Timer.scheduledTimer(withTimeInterval: s, repeats: false) { [weak self] _ in self?.stop() }
    }

    func stop() {
        guard !done else { return }
        engine.stop()
        engine.inputNode.removeTap(onBus: 0)
        request?.endAudio()
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.7) { [weak self] in self?.finish() }
    }

    private func finish() {
        guard !done else { return }
        done = true
        silence?.invalidate()
        maxTimer?.invalidate()
        if engine.isRunning {
            engine.stop()
            engine.inputNode.removeTap(onBus: 0)
        }
        task?.cancel()
        task = nil
        request = nil
        onFinal?(text.trimmingCharacters(in: .whitespacesAndNewlines))
    }
}

