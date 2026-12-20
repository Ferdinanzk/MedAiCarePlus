/** The old names of the buttons, for the pages that are not rebuilt yet: the looks are components/ui/buttons.ts's. Goes
 *  with the last of those pages; new work uses <Button look="…">. */
import { LOOKS } from '../components/ui/buttons';

export const PRIMARY = `${LOOKS.filled} w-full flex-wrap`;
export const QUIET = `${LOOKS.outlined} w-full flex-wrap min-h-[56px]`;
export const REMOVE = `${LOOKS.leave} w-full flex-wrap min-h-[56px]`;
export const BACK = `${LOOKS.link} -ml-gutter-sm`;
export const DOSE_PRIMARY = LOOKS.dose;
export const DOSE_SECONDARY = `${LOOKS.outlined} w-full min-h-[56px]`;
export const SMALL = `${LOOKS.outlined} w-full min-h-[56px]`;
