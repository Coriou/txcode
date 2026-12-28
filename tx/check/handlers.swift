import AppKit

// Ask Launch Services which application would actually open each URL.
for argument in CommandLine.arguments.dropFirst() {
    let url = argument.hasPrefix("/") ? URL(fileURLWithPath: argument) : URL(string: argument)!
    print(NSWorkspace.shared.urlForApplication(toOpen: url)?.path ?? "-")
}
