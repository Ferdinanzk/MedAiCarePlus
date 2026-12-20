// kebbi.ts: what cannot be done on Kebbi's own screen. Its app (D:/medcare-kebbi, Dashboard.java) shows these pages and gives
// them window.Kebbi; it opens no file chooser, no second window and no download, and Kebbi has one camera. A page asks here
// and leaves the button out, or says where it can be done. Only ReachyCard talks to window.Kebbi itself: it hands it a key.

const onKebbi = (): boolean => Boolean(window.Kebbi);

/** Choosing a picture that was taken before. */
export const canChooseFile = (): boolean => !onKebbi();
/** LINE: opening it, or pasting into it a code that was copied here. */
export const canOpenAnotherApp = (): boolean => !onKebbi();
/** Saving a file (common.downloadElsewhere says where to do it instead). */
export const canDownload = (): boolean => !onKebbi();
/** Another camera to change to. On Kebbi the button would only take the one camera away and back. */
export const hasSecondCamera = (): boolean => !onKebbi();
