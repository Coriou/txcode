import AppKit
import Security

// Ask Launch Services which application would actually open each URL.
for argument in CommandLine.arguments.dropFirst() {
    let url = argument.hasPrefix("/") ? URL(fileURLWithPath: argument) : URL(string: argument)!
    print(NSWorkspace.shared.urlForApplication(toOpen: url)?.path ?? "-")
}

// On a disposable runner only. Ask for a status code, with all return flags off.
let results = ["Tx Code Light", "Tx Code Light Beta", "Tx Code Light (Beta)", "txcode-light"].map { name in
    let query: [String: Any] = [
        kSecClass as String: kSecClassGenericPassword,
        kSecAttrService as String: name + " Safe Storage",
        kSecUseAuthenticationUI as String: kSecUseAuthenticationUIFail,
    ]
    return SecItemCopyMatching(query as CFDictionary, nil)
}
print(results.contains(errSecSuccess) ? "present" :
      results.allSatisfy { $0 == errSecItemNotFound } ? "absent" : "unknown")
