import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react';

/** What a field with its name needs, in px. */
const FIELD = 120;

/**
 * The end of a long form (what will happen, and the save button), kept in sight at the bottom while the form scrolls. Where
 * it would hide most of the form (very large text, a low window, a keyboard that leaves no room for a field) it stands at
 * the end like the rest; `show` then brings it into view. `page`: the form is a page and not a window, so the end lies over
 * it with an edge of its own, above the tab bar (--tabbar, Menu.tsx). Decided again when the window changes its size.
 */
export default function FormEnd({ show, page = false, children }: { show: boolean; page?: boolean; children: ReactNode }) {
  const ref = useRef<HTMLDivElement>(null);
  const [pinned, setPinned] = useState(true);
  useLayoutEffect(() => {
    const end = ref.current;
    const form = end?.parentElement;
    if (!end || !form) return;
    const below = () => parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--tabbar')) || 0;
    const decide = () => setPinned(page ? end.offsetHeight <= (window.innerHeight - below()) * 0.4
      : end.offsetHeight <= form.clientHeight * 0.6 && form.clientHeight - end.offsetHeight >= FIELD);
    const observer = new ResizeObserver(decide);
    observer.observe(end);
    observer.observe(form);
    window.addEventListener('resize', decide);
    return () => {
      observer.disconnect();
      window.removeEventListener('resize', decide);
    };
  }, [page]);
  useEffect(() => {
    if (show && !pinned) ref.current?.scrollIntoView({ block: 'start' });
  }, [show, pinned]);
  return (
    <div ref={ref} className={`flex flex-col gap-gutter-sm bg-surface-container-lowest px-gutter-lg py-gutter-md low:py-gutter-sm ${
      page ? 'rounded-xl pb-[calc(16px_+_max(0px,_env(safe-area-inset-bottom,0px)_-_var(--tabbar,0px)))] border border-outline-variant/50 shadow-lg' : ''} ${
      !pinned ? '' : page ? 'sticky bottom-[var(--tabbar,0px)]' : 'sticky -bottom-px'}`}>
      {children}
    </div>
  );
}
