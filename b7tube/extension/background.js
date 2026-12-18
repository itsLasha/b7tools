// Toolbar button / Alt+P: toggle Picture-in-Picture for the video on the YouTube tab.
// Prefers the active tab; if it isn't YouTube, uses a YouTube tab that is playing sound.

function togglePip() {
  if (document.pictureInPictureElement) {
    document.exitPictureInPicture();
    return "closed";
  }
  const videos = [...document.querySelectorAll("video")]
    .filter((v) => v.readyState > 0 && v.videoWidth > 0)
    .sort((a, b) => (b.offsetWidth * b.offsetHeight) - (a.offsetWidth * a.offsetHeight));
  const v = videos.find((x) => !x.paused) || videos[0];
  if (!v) return "no-video";
  v.disablePictureInPicture = false;
  v.requestPictureInPicture().catch(() => {});
  return "opened";
}

const isYouTube = (tab) => /^https?:\/\/([a-z0-9-]+\.)*youtube\.com\//.test(tab?.url || "");

chrome.action.onClicked.addListener(async (tab) => {
  let target = isYouTube(tab) ? tab : null;
  if (!target) {
    const tabs = await chrome.tabs.query({ url: "*://*.youtube.com/*" });
    target = tabs.find((t) => t.audible) || tabs.find((t) => /\/watch|\/shorts\//.test(t.url || "")) || null;
  }
  if (!target) return;
  try {
    await chrome.scripting.executeScript({ target: { tabId: target.id }, func: togglePip });
  } catch (e) {
    console.warn("b7tube:", e);
  }
});
