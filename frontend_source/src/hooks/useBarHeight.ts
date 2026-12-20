import { useLayoutEffect, useRef } from 'react';

/** For a bar that keeps to the top or the bottom of the screen: how high it is now stands in a CSS variable, which is not
 *  set where there is no bar. Everything that must not lie under it reads that (index.css, FormEnd), never a number of its
 *  own. The bar gets the answer as its `ref`. */
export function useBarHeight<Bar extends HTMLElement>(name: '--topbar' | '--tabbar') {
  const bar = useRef<Bar>(null);
  useLayoutEffect(() => {
    const root = document.documentElement.style;
    const measure = () => root.setProperty(name, `${bar.current?.offsetHeight ?? 0}px`);
    const observer = new ResizeObserver(measure);
    measure();
    observer.observe(bar.current!);
    return () => {
      observer.disconnect();
      root.removeProperty(name);
    };
  }, [name]);
  return bar;
}
