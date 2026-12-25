import { IC } from './icons'
import { ART } from './artdata'

export function Icon({ n, c }: { n: string; c?: string }) {
  return <svg className={'ic' + (c ? ' ' + c : '')} viewBox="0 0 24 24" aria-hidden="true" dangerouslySetInnerHTML={{ __html: IC[n] || '' }} />
}
export function Art({ k }: { k: string }) {
  return <svg className="art" viewBox="0 0 240 112" preserveAspectRatio="xMidYMid meet" aria-hidden="true" dangerouslySetInnerHTML={{ __html: ART[k] || ART.stack }} />
}
