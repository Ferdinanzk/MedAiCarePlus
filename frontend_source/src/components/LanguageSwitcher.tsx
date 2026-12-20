import { useTranslation } from 'react-i18next';
import Icon from './ui/Icon';

/** `over`: the drawing above the word, for the rail (Menu.tsx), in the shape of the way back there (buttons.ts). */
export default function LanguageSwitcher({ over = false }: { over?: boolean }) {
  const { i18n } = useTranslation();

  const toggleLanguage = () => {
    const newLang = i18n.language === 'zh-TW' ? 'en' : 'zh-TW';
    i18n.changeLanguage(newLang);
  };

  return (
    <button
      type="button"
      onClick={toggleLanguage}
      className={`inline-flex shrink-0 items-center justify-center bg-surface-container-low font-label text-on-surface transition duration-100 hover:bg-surface-container-high active:scale-[0.97] ${
        over ? 'h-[56px] w-full flex-col gap-[2px] rounded-md text-[min(1.125rem,20px)] font-semibold leading-tight' : 'min-h-[48px] gap-gutter-xs rounded-full px-gutter-md text-label-md'}`}
    >
      <Icon name="language" className={`text-primary ${over ? 'text-[1.25em]' : 'text-title-md'}`} />
      <span>{i18n.language === 'zh-TW' ? '中文' : 'EN'}</span>
    </button>
  );
}
