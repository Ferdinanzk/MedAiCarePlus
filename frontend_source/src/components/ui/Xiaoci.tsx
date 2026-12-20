import small from '../../assets/xiaoci-128.webp';
import large from '../../assets/xiaoci-256.webp';

const SIZES = {
  sm: 'h-12 w-12 border border-outline-variant/50',
  md: 'h-16 w-16 border-2 border-surface-container-lowest shadow-sm',
  lg: 'h-24 w-24 border-2 border-surface-container-lowest shadow-sm',
  /** Beside the sign-in of a wide screen. */
  xl: 'h-36 w-36 border-2 border-outline-variant/50 shadow-sm',
};
const PIXELS = { sm: 48, md: 64, lg: 96, xl: 144 };

/** The picture of 小慈. Its name always stands beside it, so a screen reader skips the picture. */
export default function Xiaoci({ size = 'md' }: { size?: keyof typeof SIZES }) {
  const pixels = PIXELS[size];
  return <img src={pixels > 64 ? large : small} srcSet={`${small} 128w, ${large} 256w`} sizes={`${pixels}px`} alt=""
    width={pixels} height={pixels} className={`shrink-0 rounded-full object-cover ${SIZES[size]}`} />;
}
