import QtQuick
import org.kde.kquickcontrolsaddons as Addons

/**
 * What is in the clipboard, read once, at the moment the user asks for it. Whoever creates this object destroys it
 * right after: while it does not exist, nothing follows what is copied.
 */
QtObject {
    readonly property var formats: _clipboard.formats
    readonly property bool hasText: formats.some(f => f.split(";")[0] === "text/plain")
    readonly property bool hasImage: formats.some(f => f.startsWith("image/") || f === "application/x-qt-image")
    /** Mark used by password managers. */
    readonly property bool secret: formats.includes("x-kde-passwordManagerHint")

    property Addons.Clipboard _clipboard: Addons.Clipboard {}

    /** Files copied in the file manager. A link to a page does not count. */
    function files() {
        const list = formats.includes("text/uri-list") ? _clipboard.contentFormat("text/uri-list") : [];
        const urls = (Array.isArray(list) ? list : String(list).split(/\r?\n/)).map(String).filter(u => u && !u.startsWith("#"));
        return urls.every(u => u.startsWith("file:")) ? urls : [];
    }
    function text() {
        return String(_clipboard.contentFormat("text/plain") ?? "");
    }
    /** The original bytes, not converted, with preference for PNG; `null` if they do not come as bytes. */
    function image() {
        const data = _clipboard.contentFormat("application/x-qt-image");  // "image/png" would return the image already decoded
        return data instanceof ArrayBuffer && data.byteLength ? data : null;
    }
}
