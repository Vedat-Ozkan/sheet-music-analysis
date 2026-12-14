(() => {
  const show = document.querySelector('.show');
  if (!show) return;
  const slides = [...show.querySelectorAll('.show-slide')];
  const dots = [...show.querySelectorAll('.show-dot')];
  const caption = show.querySelector('.show-cap');
  const pauseButton = show.querySelector('.show-pause');
  const slideTime = 7000;
  let current = 0;
  let timer = 0;
  let due = 0;
  let left = slideTime;
  let hovered = false;
  let paused = false;
  let visible = false;

  function ink() {
    return slides[current].querySelector('.show-ink');
  }

  function go(index) {
    current = (index + slides.length) % slides.length;
    slides.forEach((slide, i) => {
      slide.hidden = i !== current;
      slide.classList.toggle('is-active', i === current);
    });
    dots.forEach((dot, i) => dot.toggleAttribute('aria-current', i === current));
    caption.innerHTML = slides[current].dataset.caption;
    play();
  }

  function play() {
    clearTimeout(timer);
    show.classList.remove('is-playing');
    void show.offsetWidth;
    show.classList.add('is-playing');
    slides[current].querySelectorAll('animateMotion').forEach((a) => a.beginElementAt(parseFloat(a.dataset.at)));
    left = slideTime;
    freeze(paused || !visible);
    schedule();
  }

  function freeze(on) {
    show.classList.toggle('is-frozen', on);
    const svg = ink();
    if (svg) on ? svg.pauseAnimations() : svg.unpauseAnimations();
  }

  function schedule() {
    clearTimeout(timer);
    if (hovered || paused || !visible) return;
    due = Date.now() + left;
    timer = setTimeout(() => go(current + 1), left);
  }

  function stopClock() {
    clearTimeout(timer);
    if (due) left = Math.max(due - Date.now(), 0);
    due = 0;
  }

  function setPaused(on) {
    paused = on;
    pauseButton.setAttribute('aria-pressed', String(on));
    pauseButton.setAttribute('aria-label', on ? 'Play the examples' : 'Pause the examples');
    if (on) stopClock();
    freeze(paused || !visible);
    if (!on) schedule();
  }

  show.querySelector('.show-prev').addEventListener('click', () => go(current - 1));
  show.querySelector('.show-next').addEventListener('click', () => go(current + 1));
  dots.forEach((dot, i) => dot.addEventListener('click', () => go(i)));
  pauseButton.addEventListener('click', () => setPaused(!paused));
  show.addEventListener('pointerenter', (e) => { if (e.pointerType !== 'mouse') return; hovered = true; stopClock(); });
  show.addEventListener('pointerleave', (e) => { if (e.pointerType !== 'mouse') return; hovered = false; left = Math.max(left, 2500); schedule(); });

  new IntersectionObserver(([entry]) => {
    const wasVisible = visible;
    visible = entry.isIntersecting;
    if (visible && !wasVisible) play();
    else if (!visible) { stopClock(); freeze(true); }
  }, { threshold: 0.4 }).observe(show.querySelector('.show-frame'));

  document.addEventListener('visibilitychange', () => {
    if (document.hidden) { stopClock(); freeze(true); }
    else if (visible) { freeze(paused); schedule(); }
  });

  go(0);
})();
