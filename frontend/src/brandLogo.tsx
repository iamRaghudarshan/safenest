import full from './assets/brand/safenest-logo-full.webp'
import fullWhite from './assets/brand/safenest-logo-full-white.png'

/** True when the copy is called SafeNest. Keyed on the name, not the icon:
 *  this copy has SafeNest's own icon uploaded, so an uploaded icon does not
 *  mean a rebrand. A copy renamed by its admin keeps its own icon and name. */
export function isStockBrand(b: { app_name: string }) {
  return b.app_name.trim() === 'SafeNest'
}

const ALT = 'SafeNest — secure, organize, relax'

/** The website's full logo: icon, wordmark and tagline. Both versions are in
 *  the page and CSS shows the one that suits the background (bold.css,
 *  "The website's full SafeNest logo"); `onDark` is for a place that is
 *  always dark, such as the sign-in page's purple panel. */
export function FullLogo({ onDark = false }: { onDark?: boolean }) {
  if (onDark) return <img className="brand-full" src={fullWhite} alt={ALT} />
  return (
    <span className="brand-full-pair">
      <img className="brand-full on-light" src={full} alt={ALT} />
      <img className="brand-full on-dark" src={fullWhite} alt="" aria-hidden="true" />
    </span>
  )
}
