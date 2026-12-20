import { useEffect, useState } from 'react';
import { fetchReachyStatus, type ReachyStatus } from '../lib/reachy-api';

const REFRESH_MS = 30_000;

/** 小慈's state as the server last heard it, read again every 30 s and when the page is shown again. Null until it is
 *  known and after a read that failed: the page then says nothing about 小慈. */
export function useRobot(): ReachyStatus | null {
  const [robot, setRobot] = useState<ReachyStatus | null>(null);
  useEffect(() => {
    let alive = true;
    const read = () => fetchReachyStatus().then(next => { if (alive) setRobot(next); }, () => { if (alive) setRobot(null); });
    const shown = () => { if (!document.hidden) void read(); };
    void read();
    const timer = window.setInterval(() => void read(), REFRESH_MS);
    document.addEventListener('visibilitychange', shown);
    return () => {
      alive = false;
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', shown);
    };
  }, []);
  return robot;
}
