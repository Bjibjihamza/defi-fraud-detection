import { Box, ChevronRight, Menu, Shield, X } from 'lucide-react';
import { useEffect, useRef } from 'react';
import { NavLink, Outlet, useLocation, useNavigationType } from 'react-router-dom';
import { destinations, unknownPage } from '../routes';

const nested = ['/investigation', '/blockchain-audit', '/ml-data-quality', '/infrastructure']; // Destinations with their own sub-pages.

function Sidebar({ onSelect }: { onSelect?: () => void }) {
  return (
    <div className="sidebar-content">
      <NavLink to="/" onClick={onSelect} className="brand" aria-label="DeFi Sentinel home">
        <span className="brand-mark" aria-hidden="true"><Shield size={22} strokeWidth={2} /></span>
        <span>DeFi<strong>Sentinel</strong></span>
      </NavLink>
      <nav aria-label="Primary navigation" className="sidebar-nav">
        {(['Monitoring', 'System'] as const).map((group) => (
          <section key={group} aria-label={group}>
            <p className="nav-label">{group}</p>
            {destinations.filter((item) => item.group === group).map(({ path, title, icon: Icon }) => (
              <NavLink key={path} to={path} end={!nested.includes(path)} onClick={onSelect} className="nav-item">
                <Icon size={17} strokeWidth={1.7} aria-hidden="true" />
                <span>{title}</span>
              </NavLink>
            ))}
          </section>
        ))}
      </nav>
      <div className="sidebar-environment">
        <span className="environment-icon"><Box size={17} aria-hidden="true" /></span>
        <div>
          <strong>Local workspace</strong>
          <span>Development network</span>
        </div>
      </div>
    </div>
  );
}

export function Shell() {
  const location = useLocation();
  const navigation = useNavigationType();
  const main = useRef<HTMLElement>(null);
  const previous = useRef(location.pathname);
  const dialog = useRef<HTMLDialogElement>(null);
  const menuButton = useRef<HTMLButtonElement>(null);
  const title = destinations.find(({ path }) => path === (location.pathname.replace(/\/$/, '') || '/')
    || (nested.includes(path) && location.pathname.startsWith(`${path}/`)))
    ?.title ?? unknownPage.title;

  useEffect(() => {
    document.title = `${title} · DeFi Sentinel`;
    dialog.current?.close();
  }, [location.pathname, title]);

  useEffect(() => {
    if (previous.current === location.pathname) return;
    previous.current = location.pathname;
    // A new page starts at its top, for the eye and for the keyboard. Going back keeps the browser's position.
    if (navigation === 'POP') return;
    main.current?.focus({ preventScroll: true });
    if (!location.hash) window.scrollTo(0, 0);
  }, [location, navigation]);

  useEffect(() => {
    const desktop = window.matchMedia('(min-width: 821px)');
    function closeAtDesktop() {
      if (desktop.matches) dialog.current?.close();
    }
    desktop.addEventListener('change', closeAtDesktop);
    return () => desktop.removeEventListener('change', closeAtDesktop);
  }, []);

  return (
    <div className="app-shell">
      <a className="skip-link" href="#main-content">Skip to content</a>
      <aside className="desktop-sidebar"><Sidebar /></aside>
      <dialog
        ref={dialog}
        id="mobile-navigation"
        aria-label="DeFi Sentinel navigation"
        className="mobile-sidebar"
        onClose={() => { if (menuButton.current?.offsetWidth) menuButton.current.focus(); }}
        onClick={(event) => { if (event.target === dialog.current) dialog.current?.close(); }}
      >
        <button type="button" className="icon-button drawer-close" aria-label="Close navigation"
          onClick={() => dialog.current?.close()}><X size={20} /></button>
        <Sidebar onSelect={() => dialog.current?.close()} />
      </dialog>
      <div className="app-body">
        <header className="topbar">
          <div className="topbar-context">
            <button
              className="icon-button mobile-menu"
              type="button"
              aria-label="Open navigation"
              aria-haspopup="dialog"
              aria-controls="mobile-navigation"
              ref={menuButton}
              onClick={() => dialog.current?.showModal()}
            >
              <Menu size={20} />
            </button>
            <span className="topbar-workspace">Workspace</span>
            <ChevronRight size={14} aria-hidden="true" className="topbar-divider" />
            <span className="topbar-current">{title}</span>
          </div>
          <span className="topbar-environment"><Box size={15} aria-hidden="true" /> Local deployment</span>
        </header>
        <main ref={main} id="main-content" tabIndex={-1} className="content-wrap"><Outlet /></main>
      </div>
    </div>
  );
}
