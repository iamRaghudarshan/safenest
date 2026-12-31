// The play button of the website's two videos: the advert on the home page and
// the how-to video on the guide. An external file because the site's
// Content-Security-Policy is script-src 'self', which blocks inline <script>.
//
// Both pages work without this file. Each video is a plain
// <video controls preload="none">, so the browser's own controls play it and
// nothing of its 6 or 10 MB loads before somebody asks. What this file adds:
//
//   - the big round button over the cover picture, with the length beside it;
//   - one count per page view when a video is played, for the owner's Growth
//     screen. A number and nothing else: no cookie, no id, nothing about who
//     pressed. Cloudflare serves most plays from its own copy of the file, so
//     the server cannot count them by watching requests.
document.querySelectorAll('.vid').forEach((box) => {
  const video = box.querySelector('video');
  const play = box.querySelector('.vid-play');
  const len = box.querySelector('.vid-len');
  if (!video || !play) return;

  // Until Play the cover is clean; the browser's control bar arrives with it.
  video.controls = false;
  play.hidden = false;
  if (len) len.hidden = false;

  const start = () => {
    play.hidden = true;
    if (len) len.hidden = true;
    video.controls = true;
    const started = video.play();
    // A browser that will not start it still has its own controls showing.
    if (started && started.catch) started.catch(() => {});
  };

  play.addEventListener('click', () => { start(); video.focus(); });
  // A press anywhere on the cover counts, not only on the button.
  video.addEventListener('click', () => { if (!video.controls) start(); });

  let counted = false;
  video.addEventListener('play', () => {
    play.hidden = true;
    if (len) len.hidden = true;
    video.controls = true;
    if (counted) return;
    counted = true;
    try {
      fetch('/api/public/video-play', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ video: box.dataset.video || '' }),
        keepalive: true,
      }).catch(() => {});
    } catch (e) { /* a count must never become an error on the page */ }
  });

  video.addEventListener('ended', () => {
    play.setAttribute('aria-label', 'Play the video again');
    play.hidden = false;
  });
});
