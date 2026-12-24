"""Native, signature-enforced Sparkle 2 updater for YUBSUB Desktop.

Sparkle owns downloading, verification, replacement and relaunch. This module
only asks Sparkle whether a newer version exists each time YUBSUB opens, and
opens Sparkle's own update window. It never downloads or executes update files
itself. Only load it inside an .app with an embedded public key.
"""

import os
import threading
from pathlib import Path
from xml.etree import ElementTree as ET

CHECK_SECONDS = 25
SPARKLE = "{http://www.andymatuschak.org/xml-namespaces/sparkle}"
# Sparkle refuses even to check from a disk image or straight from Downloads.
CANNOT_UPDATE_HERE = (1003, 1005)

_controller = None
_delegate = None  # Sparkle keeps only a weak reference, so hold it here.
_check_lock = threading.Lock()
_answered = threading.Event()
_answer = None


def _record(answer):
    """Keep the first answer of a check; Sparkle also reports the check ending."""
    global _answer
    if not _answered.is_set():
        _answer = answer
        _answered.set()


def _make_delegate():
    from Foundation import NSObject

    class YubsubUpdateDelegate(NSObject):
        def updater_didFindValidUpdate_(self, updater, item):
            _record({"ok": True, "update_available": True,
                     "version": str(item.displayVersionString())})

        def updaterDidNotFindUpdate_error_(self, updater, error):
            _record({"ok": True, "update_available": False})

        def updater_didAbortWithError_(self, updater, error):
            _record({"ok": False, "error": "Could not check for updates. Try again later.",
                     "misplaced": int(error.code()) in CANNOT_UPDATE_HERE})

    return YubsubUpdateDelegate.alloc().init()


def start_updater():
    """Must be invoked on macOS's main thread before webview starts its loop."""
    global _controller, _delegate
    if os.name != "posix" or not getattr(__import__("sys"), "frozen", False):
        return False
    from Foundation import NSBundle
    bundle = NSBundle.mainBundle()
    key = bundle.objectForInfoDictionaryKey_("SUPublicEDKey")
    if not key:
        return False

    framework = Path(str(bundle.bundlePath())) / "Contents" / "Frameworks" / "Sparkle.framework"
    if not framework.is_dir():
        raise RuntimeError("Secure updater is configured but Sparkle.framework is missing.")

    import objc
    objc.loadBundle("Sparkle", {}, bundle_path=str(framework))
    controller_type = objc.lookUpClass("SPUStandardUpdaterController")
    _delegate = _make_delegate()
    _controller = controller_type.alloc().initWithUpdaterDelegate_userDriverDelegate_(_delegate, None)
    if _controller is None:
        raise RuntimeError("Unable to initialize Sparkle updater.")
    return True


def updater_available():
    return _controller is not None


def _when_idle(action, attempts=40):
    """Run on the Cocoa thread once Sparkle has finished its previous check."""
    from PyObjCTools.AppHelper import callAfter, callLater

    def attempt(left):
        if _controller.updater().canCheckForUpdates():
            action()
        elif left:
            callLater(0.25, attempt, left - 1)

    callAfter(attempt, attempts)


def _newer_in_feed(feed, build):
    """Version of the feed's release if it is newer than this build, else None."""
    item = ET.fromstring(feed).find("channel/item")
    if int(item.findtext(SPARKLE + "version")) > int(build):
        return item.findtext(SPARKLE + "shortVersionString")
    return None


def _check_misplaced_app(bundle):
    """Read the feed ourselves. Nothing is downloaded or installed from it."""
    from Foundation import NSURL, NSData
    try:
        url = NSURL.URLWithString_(bundle.objectForInfoDictionaryKey_("SUFeedURL"))
        version = _newer_in_feed(bytes(NSData.dataWithContentsOfURL_(url)),
                                 bundle.objectForInfoDictionaryKey_("CFBundleVersion"))
    except (AttributeError, TypeError, ValueError, ET.ParseError):
        return {"ok": False, "error": "Could not check for updates. Try again later."}
    if version is None:
        return {"ok": True, "update_available": False}
    return {"ok": True, "update_available": True, "version": version, "misplaced": True}


def check_for_update():
    """Ask Sparkle, without showing anything, whether an update exists.

    Call from a worker thread (pywebview runs bridge calls on one): Sparkle
    answers on the Cocoa thread.
    """
    global _answer
    if _controller is None:
        return {"ok": False, "error": "Signed updates are not configured."}
    from Foundation import NSBundle
    bundle = NSBundle.mainBundle()
    current = str(bundle.objectForInfoDictionaryKey_("CFBundleShortVersionString"))
    with _check_lock:
        _answer = None
        _answered.clear()
        _when_idle(lambda: _controller.updater().checkForUpdateInformation())
        if not _answered.wait(CHECK_SECONDS):
            return {"ok": False, "error": "Could not check for updates. Try again later."}
        result = dict(_answer)
    if not result["ok"] and result.get("misplaced"):
        result = _check_misplaced_app(bundle)
    result["current"] = current
    if result.get("update_available"):
        result["method"] = "sparkle"
    return result


def start_update():
    """Open Sparkle's update window, or bring it to the front."""
    if _controller is None:
        return {"ok": False, "error": "Signed updates are not configured."}
    _when_idle(lambda: _controller.checkForUpdates_(None))
    return {"ok": True}
