import Icon from './Icon';
import type { IconName } from './icons';
import { TONES, type Tone } from './tones';

const SIZES = {
  md: 'h-11 w-11 text-title-lg',
  lg: 'h-16 w-16 text-headline-lg',
};
const FACES = {
  md: 'h-11 w-11 text-headline-lg',
  lg: 'h-16 w-16 text-[2.75rem]',
};

/** A drawing on its round ground: before a row, above a result (`lg`). `square` is a tile's. `face`: a mood, drawn so
 *  large that its eyes and mouth can be read. */
export default function Disc({ icon, tone, size = 'md', square = false, face = false }: {
  icon: IconName; tone: Tone; size?: keyof typeof SIZES; square?: boolean; face?: boolean;
}) {
  return (
    <span className={`flex shrink-0 items-center justify-center ${square ? 'rounded-md' : 'rounded-full'} ${(face ? FACES : SIZES)[size]} ${TONES[tone]}`}>
      <Icon name={icon} />
    </span>
  );
}
