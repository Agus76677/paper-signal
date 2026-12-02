/* Original, dependency-free sonic signatures. Nothing plays before a gesture. */
(() => {
  "use strict";
  let context = null;
  let enabled = false;
  let last = 0;
  let voices = [];
  const patterns = {
    1: [[440, 0, .16]],
    2: [[523.25, 0, .23], [783.99, .12, .28]],
    3: [[659.25, 0, .38], [830.61, .12, .4], [987.77, .24, .52]],
  };
  function stop() {
    voices.forEach((voice) => { try { voice.stop(); } catch (_) { /* ended */ } });
    voices = [];
  }
  window.PaperAudio = {
    patterns,
    get enabled() { return enabled; },
    async toggle() {
      if (enabled) { enabled = false; stop(); return false; }
      const Audio = window.AudioContext || window.webkitAudioContext;
      if (!Audio) throw new Error("当前浏览器不支持音效");
      context = context || new Audio();
      await context.resume();
      enabled = context.state === "running";
      if (!enabled) throw new Error("请再次点击开启音效");
      last = 0;
      return enabled;
    },
    play(stars) {
      if (!enabled || !context || context.state !== "running" || document.hidden || !patterns[stars]) return;
      if (context.currentTime - last < .7 && last) return;
      stop();
      last = context.currentTime;
      patterns[stars].forEach(([frequency, delay, duration]) => {
        const start = context.currentTime + .015 + delay;
        const oscillator = context.createOscillator();
        const gain = context.createGain();
        oscillator.type = "sine";
        oscillator.frequency.setValueAtTime(frequency, start);
        gain.gain.setValueAtTime(.0001, start);
        gain.gain.exponentialRampToValueAtTime(.085, start + .012);
        gain.gain.exponentialRampToValueAtTime(.0001, start + duration);
        oscillator.connect(gain);
        gain.connect(context.destination);
        oscillator.start(start);
        oscillator.stop(start + duration + .02);
        voices.push(oscillator);
        oscillator.onended = () => { oscillator.disconnect(); gain.disconnect(); };
      });
    },
  };
  document.addEventListener("visibilitychange", () => { if (document.hidden) stop(); });
})();
