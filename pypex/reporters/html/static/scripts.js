document.addEventListener('DOMContentLoaded', function() {
    // Initialize core functionality
    initializeSidebar();
    initializeNavigation();
    initializeSearch();
    initializeKeyboardShortcuts();
    initializeResponsive();
    initializeTooltips();
    autoExpandBehavior();
});

function safeStorageGet(key) {
    try {
        return window.localStorage ? window.localStorage.getItem(key) : null;
    } catch (e) {
        return null;
    }
}

function safeStorageSet(key, value) {
    try {
        if (window.localStorage) {
            window.localStorage.setItem(key, String(value));
        }
    } catch (e) {
        // Ignorar errores de almacenamiento (p. ej. SecurityError en file:// o sandbox)
    }
}

function initializeSidebar() {
    const sidebar = document.querySelector('.sidebar');
    const sidebarTabs = document.querySelectorAll('.sidebar-tab');
    const sidebarPanels = document.querySelectorAll('.sidebar-panel');
    const contentPanels = document.querySelectorAll('.main-content-panel');

    // Tab switching functionality
    sidebarTabs.forEach((tab, index) => {
        tab.addEventListener('click', function() {
            // Remove active class from all tabs and panels
            sidebarTabs.forEach(t => t.classList.remove('active'));
            sidebarPanels.forEach(p => p.classList.remove('active'));

            // Add active class to clicked tab and corresponding panel
            this.classList.add('active');
            if (sidebarPanels[index]) {
                sidebarPanels[index].classList.add('active');
            }

            // Control main content based on data-content attribute
            const contentType = this.getAttribute('data-content');
            if (contentType) {
                switchMainContent(contentType);
            }

            // Save active tab
            safeStorageSet('active-sidebar-tab', index);

            // If sidebar is collapsed, expand it when tab is clicked
            const container = document.querySelector('.container');
            if (container && container.classList.contains('sidebar-collapsed')) {
                toggleSidebar();
            }
        });
    });

    // Restore saved active tab or default to first tab
    const savedTab = safeStorageGet('active-sidebar-tab');
    let activeTabIndex = 0; // Default to explorer tab

    if (savedTab !== null && parseInt(savedTab) < sidebarTabs.length) {
        activeTabIndex = parseInt(savedTab);
    }

    // Ensure only the correct tab and panel are active
    sidebarTabs.forEach((tab, index) => {
        tab.classList.remove('active');
        if (index === activeTabIndex) {
            tab.classList.add('active');
        }
    });

    sidebarPanels.forEach((panel, index) => {
        panel.classList.remove('active');
        if (index === activeTabIndex) {
            panel.classList.add('active');
        }
    });

    // Set initial main content based on the active tab
    const activeTab = sidebarTabs[activeTabIndex];
    if (activeTab) {
        const contentType = activeTab.getAttribute('data-content');
        if (contentType) {
            switchMainContent(contentType);
        }
    }

    // Restore saved sidebar state
    const savedCollapsed = safeStorageGet('sidebar-collapsed') === 'true';
    if (savedCollapsed) {
        toggleSidebar();
    }
}

function switchMainContent(contentType) {
    const contentPanels = document.querySelectorAll('.main-content-panel');

    // Hide all content panels
    contentPanels.forEach(panel => {
        panel.classList.remove('active');
    });

    // Show the appropriate content panel
    const targetPanel = document.getElementById(`content-${contentType}`);
    if (targetPanel) {
        targetPanel.classList.add('active');
    }

    // Save active content type
    safeStorageSet('active-main-content', contentType);
}

// Global function to switch main tabs (called from navigation) - now controls sidebar
function switchMainTab(tabName) {
    // Map content names to sidebar tab indices
    const contentMap = {
        'analysis': 0,      // Explorer tab
        'metrics-docs': 2   // Metrics tab
    };

    const tabIndex = contentMap[tabName];
    if (tabIndex !== undefined) {
        const targetTab = document.querySelectorAll('.sidebar-tab')[tabIndex];
        if (targetTab) {
            targetTab.click();
        }
    }
}

function toggleSidebar() {
    const container = document.querySelector('.container');
    const sidebar = document.querySelector('.sidebar');
    const isCollapsed = container.classList.contains('sidebar-collapsed');

    if (isCollapsed) {
        container.classList.remove('sidebar-collapsed');
        sidebar.classList.remove('collapsed');
    } else {
        container.classList.add('sidebar-collapsed');
        sidebar.classList.add('collapsed');
    }

    // Save preference
    safeStorageSet('sidebar-collapsed', !isCollapsed);
}

function initializeNavigation() {
    // Smooth scrolling for navigation links
    document.querySelectorAll('a[href^="#"]').forEach(anchor => {
        anchor.addEventListener('click', function (e) {
            e.preventDefault();
            if (window.innerWidth <= 768 && this.closest('.sidebar')) {
                const sidebar = document.querySelector('.sidebar');
                if (sidebar && sidebar.classList.contains('mobile-open')) {
                    toggleMobileSidebar();
                }
            }
            const target = document.querySelector(this.getAttribute('href'));
            if (target) {
                target.scrollIntoView({
                    behavior: 'smooth',
                    block: 'start'
                });

                // Update active nav item
                updateActiveNavItem(this.getAttribute('href'));
            }
        });
    });

    // Highlight active section on scroll
    highlightActiveSection();
}

function updateActiveNavItem(href) {
    document.querySelectorAll('.nav-list a').forEach(link => {
        link.classList.remove('active');
    });

    const activeLink = document.querySelector(`.nav-list a[href="${href}"]`);
    if (activeLink) {
        activeLink.classList.add('active');
    }
}

function highlightActiveSection() {
    const sections = document.querySelectorAll('[id]');
    const navLinks = document.querySelectorAll('.nav-list a[href^="#"]');

    const observer = new IntersectionObserver(entries => {
        entries.forEach(entry => {
            if (entry.isIntersecting && entry.intersectionRatio > 0.3) {
                const id = entry.target.id;
                const activeLink = document.querySelector(`.nav-list a[href="#${id}"]`);

                // Remove active class from all nav links
                navLinks.forEach(link => link.classList.remove('active'));

                // Add active class to current section link
                if (activeLink) {
                    activeLink.classList.add('active');
                }
            }
        });
    }, {
        threshold: [0.1, 0.3, 0.5],
        rootMargin: '-10% 0px -60% 0px'
    });

    sections.forEach(section => observer.observe(section));
}

function initializeSearch() {
    const searchInput = document.getElementById('module-search');
    if (!searchInput) return;

    const explorerContent = document.querySelector('.explorer-panel .explorer-content') ||
                            document.querySelector('.explorer-content');
    if (!explorerContent) return;

    // El filtrado es in-place (clases CSS), así que los listeners del árbol se conservan.
    // Se guarda el estado .open de los <details> al iniciar la búsqueda para restaurarlo.
    const searchState = { savedOpenStates: null };
    let searchTimeout;

    searchInput.addEventListener('input', function() {
        clearTimeout(searchTimeout);
        const query = this.value.toLowerCase().trim();

        // Debounce search
        searchTimeout = setTimeout(() => {
            performHierarchicalSearch(query, explorerContent, searchState);
        }, 150);
    });

    // Clear search on escape
    searchInput.addEventListener('keydown', function(e) {
        if (e.key === 'Escape') {
            clearTimeout(searchTimeout);
            this.value = '';
            performHierarchicalSearch('', explorerContent, searchState);
            this.blur();
        }
    });
}

function performHierarchicalSearch(query, explorerContent, searchState) {
    clearSearchHighlights(explorerContent);

    if (query.length < 2) {
        clearSearchFilter(explorerContent, searchState);
        return;
    }

    // Guardar el estado .open previo solo al comenzar una búsqueda
    if (!searchState.savedOpenStates) {
        searchState.savedOpenStates = new Map();
        explorerContent.querySelectorAll('details').forEach(details => {
            searchState.savedOpenStates.set(details, details.open);
        });
    }

    explorerContent.querySelectorAll('.search-hidden').forEach(element => {
        element.classList.remove('search-hidden');
    });

    // Archivos: visibles solo si coinciden
    explorerContent.querySelectorAll('.module-list li').forEach(item => {
        const link = item.querySelector('a');
        const matches = link ? elementMatchesQuery(link, query) : false;
        item.classList.toggle('search-hidden', !matches);
    });

    // Carpetas cuyo nombre coincide: se muestran con todo su contenido
    const groups = Array.from(explorerContent.querySelectorAll('.package-group'));
    const matchedGroups = groups.filter(group => {
        const header = group.querySelector(':scope > summary .folder-content');
        return header ? elementMatchesQuery(header, query) : false;
    });

    matchedGroups.forEach(group => {
        group.querySelectorAll('.module-list li').forEach(item => {
            item.classList.remove('search-hidden');
        });
    });

    groups.forEach(group => {
        const visible = matchedGroups.some(matched => matched.contains(group) || group.contains(matched)) ||
                        group.querySelector('.module-list li:not(.search-hidden)') !== null;
        group.classList.toggle('search-hidden', !visible);
        if (visible) {
            group.open = true;
        }
    });

    highlightSearchTermsInHierarchy(explorerContent, query);
}

function clearSearchFilter(explorerContent, searchState) {
    explorerContent.querySelectorAll('.search-hidden').forEach(element => {
        element.classList.remove('search-hidden');
    });

    if (searchState.savedOpenStates) {
        searchState.savedOpenStates.forEach((wasOpen, details) => {
            details.open = wasOpen;
        });
        searchState.savedOpenStates = null;
    }
}

function clearSearchHighlights(container) {
    const parents = new Set();
    container.querySelectorAll('mark.search-highlight').forEach(mark => {
        const parent = mark.parentNode;
        if (!parent) return;
        parent.replaceChild(document.createTextNode(mark.textContent), mark);
        parents.add(parent);
    });
    parents.forEach(parent => parent.normalize());
}

function isInsideSvg(node) {
    const parent = node.nodeType === Node.TEXT_NODE ? node.parentElement : node;
    return Boolean(parent && parent.closest('svg'));
}

function getSearchableText(element) {
    // Ignora el texto de los iconos SVG (<title>) para no generar falsos positivos
    let text = '';
    const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT, null);
    let node;
    while ((node = walker.nextNode())) {
        if (!isInsideSvg(node)) {
            text += node.nodeValue;
        }
    }
    return text.toLowerCase();
}

function elementMatchesQuery(element, query) {
    // initializeTooltips() mueve 'title' a 'data-tooltip': comprobar ambos
    const title = (element.getAttribute('title') || '').toLowerCase();
    const tooltip = (element.getAttribute('data-tooltip') || '').toLowerCase();
    return getSearchableText(element).includes(query) || title.includes(query) || tooltip.includes(query);
}

function highlightSearchTermsInHierarchy(container, query) {
    if (!query || query.length < 2) return;

    const lowerQuery = query.toLowerCase();

    container.querySelectorAll('a, .folder-content').forEach(element => {
        if (element.closest('.search-hidden')) return;

        const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT, null);
        const textNodes = [];
        let node;
        while ((node = walker.nextNode())) {
            // Saltar nodos de texto dentro de <svg> para no romper el <title> de los iconos
            if (isInsideSvg(node)) continue;
            if (node.nodeValue.toLowerCase().includes(lowerQuery)) {
                textNodes.push(node);
            }
        }

        textNodes.forEach(textNode => highlightTextNode(textNode, query));
    });
}

function highlightTextNode(textNode, query) {
    // Construcción segura con nodos DOM: el texto nunca se interpreta como HTML
    const text = textNode.nodeValue;
    const regex = new RegExp(escapeRegExp(query), 'gi');
    const fragment = document.createDocumentFragment();
    let lastIndex = 0;
    let match;

    while ((match = regex.exec(text)) !== null) {
        if (match[0].length === 0) break;
        if (match.index > lastIndex) {
            fragment.appendChild(document.createTextNode(text.slice(lastIndex, match.index)));
        }
        const mark = document.createElement('mark');
        mark.className = 'search-highlight';
        mark.textContent = match[0];
        fragment.appendChild(mark);
        lastIndex = match.index + match[0].length;
    }

    if (lastIndex === 0) return;

    if (lastIndex < text.length) {
        fragment.appendChild(document.createTextNode(text.slice(lastIndex)));
    }

    textNode.parentNode.replaceChild(fragment, textNode);
}

function initializeResponsive() {
    const mobileToggle = document.getElementById('mobile-menu-toggle');
    if (mobileToggle) {
        mobileToggle.addEventListener('click', function() {
            toggleMobileSidebar();
        });
    }

    const sidebar = document.querySelector('.sidebar');
    if (sidebar) {
        sidebar.addEventListener('click', function(e) {
            const target = e.target && typeof e.target.closest === 'function'
                ? e.target
                : e.target && e.target.parentElement;
            const link = target ? target.closest('.nav-list a, .module-list a') : null;
            if (link && window.innerWidth <= 768 && sidebar.classList.contains('mobile-open')) {
                toggleMobileSidebar();
            }
        });
    }

    // Mobile sidebar handling
    if (window.innerWidth <= 768) {
        setupMobileSidebar();
    }

    // Handle window resize
    window.addEventListener('resize', function() {
        if (window.innerWidth <= 768) {
            setupMobileSidebar();
        } else {
            cleanupMobileSidebar();
        }
    });
}

function setupMobileSidebar() {
    const sidebar = document.querySelector('.sidebar');
    if (!sidebar) return null;

    // Create mobile overlay if it doesn't exist
    let overlay = document.querySelector('.mobile-overlay');
    if (!overlay) {
        overlay = document.createElement('div');
        overlay.className = 'mobile-overlay';
        document.body.appendChild(overlay);

        overlay.addEventListener('click', function() {
            toggleMobileSidebar();
        });
    }
    return overlay;
}

function toggleMobileSidebar() {
    const sidebar = document.querySelector('.sidebar');
    if (!sidebar) return;

    let overlay = document.querySelector('.mobile-overlay');
    if (!overlay) {
        overlay = setupMobileSidebar();
    }

    const isOpen = sidebar.classList.contains('mobile-open');
    const nextOpen = !isOpen;

    if (isOpen) {
        sidebar.classList.remove('mobile-open');
        if (overlay) overlay.classList.remove('active');
        document.body.style.overflow = '';
    } else {
        sidebar.classList.add('mobile-open');
        if (overlay) overlay.classList.add('active');
        document.body.style.overflow = 'hidden';
    }

    const mobileToggle = document.getElementById('mobile-menu-toggle');
    if (mobileToggle) {
        mobileToggle.setAttribute('aria-expanded', nextOpen ? 'true' : 'false');
    }
}

function cleanupMobileSidebar() {
    const sidebar = document.querySelector('.sidebar');
    const overlay = document.querySelector('.mobile-overlay');
    const mobileToggle = document.getElementById('mobile-menu-toggle');

    if (sidebar) sidebar.classList.remove('mobile-open');
    if (overlay) overlay.classList.remove('active');
    if (mobileToggle) mobileToggle.setAttribute('aria-expanded', 'false');
    document.body.style.overflow = '';
}

function autoExpandBehavior() {
    // Auto-expand first file with errors
    const errorFile = document.querySelector('.file-header.error');
    if (errorFile) {
        const details = errorFile.closest('details');
        if (details) {
            details.open = true;
            setTimeout(() => {
                errorFile.scrollIntoView({ behavior: 'smooth', block: 'center' });
            }, 300);
        }
    }

    // Expand packages by default if few files
    const totalFiles = document.querySelectorAll('.file-analysis').length;
    if (totalFiles <= 20) {
        document.querySelectorAll('.package-group').forEach(details => {
            details.open = true;
        });
    }

    // Auto-expand first package in explorer if only a few packages
    const packageGroups = document.querySelectorAll('.package-group');
    if (packageGroups.length <= 5) {
        packageGroups.forEach(group => group.open = true);
    }
}

function isEditableTarget(target) {
    if (!target) return false;
    const tagName = target.tagName;
    return tagName === 'INPUT' ||
           tagName === 'TEXTAREA' ||
           tagName === 'SELECT' ||
           target.isContentEditable === true;
}

function closeOpenModals() {
    const modals = document.querySelectorAll('.analysis-help-modal, .keyboard-help-modal');
    modals.forEach(modal => modal.remove());
    return modals.length > 0;
}

function initializeKeyboardShortcuts() {
    document.addEventListener('keydown', function(e) {
        // Escape para cerrar modales (ayuda de análisis y de atajos) y el sidebar móvil
        if (e.key === 'Escape') {
            if (closeOpenModals()) {
                return;
            }

            if (window.innerWidth <= 768) {
                const sidebar = document.querySelector('.sidebar');
                if (sidebar && sidebar.classList.contains('mobile-open')) {
                    toggleMobileSidebar();
                }
            }
            return;
        }

        // Con el foco en un campo editable solo se atiende Escape
        if (isEditableTarget(e.target)) {
            return;
        }

        const hasModifier = e.ctrlKey || e.metaKey;
        const key = (e.key || '').toLowerCase();

        // Ctrl/Cmd + F para enfocar búsqueda
        if (hasModifier && key === 'f' && !e.shiftKey && !e.altKey) {
            const searchInput = document.getElementById('module-search');
            if (searchInput) {
                e.preventDefault();

                const explorerTab = document.querySelector('.sidebar-tab[data-panel="explorer"]');
                if (explorerTab) explorerTab.click();

                searchInput.focus();
                searchInput.select();
            }
            return;
        }

        // Ctrl/Cmd + B para toggle sidebar
        if (hasModifier && key === 'b' && !e.shiftKey && !e.altKey) {
            e.preventDefault();
            if (window.innerWidth <= 768) {
                toggleMobileSidebar();
            } else {
                toggleSidebar();
            }
            return;
        }

        // ? para mostrar ayuda de atajos
        if (e.key === '?' && !hasModifier && !e.altKey) {
            e.preventDefault();
            showKeyboardHelp();
            return;
        }

        // Ctrl/Cmd + 1-3 para cambiar tabs del sidebar
        if (hasModifier && !e.shiftKey && !e.altKey && ['1', '2', '3'].includes(e.key)) {
            e.preventDefault();
            const tabIndex = parseInt(e.key, 10) - 1;
            const tab = document.querySelectorAll('.sidebar-tab')[tabIndex];
            if (tab) tab.click();
            return;
        }

        // Alt + A para ver el análisis (no secuestra Ctrl+A / Seleccionar todo)
        if (e.altKey && !hasModifier && !e.shiftKey && (e.code === 'KeyA' || key === 'a')) {
            e.preventDefault();
            const explorerTab = document.querySelector('.sidebar-tab[data-content="analysis"]');
            if (explorerTab) explorerTab.click();
            return;
        }

        // Ctrl/Cmd + M para ver la documentación de métricas
        if (hasModifier && key === 'm' && !e.shiftKey && !e.altKey) {
            e.preventDefault();
            const metricsTab = document.querySelector('.sidebar-tab[data-content="metrics-docs"]');
            if (metricsTab) metricsTab.click();
        }
    });
}

function showKeyboardHelp() {
    // Remove existing modal if any
    const existingModal = document.querySelector('.keyboard-help-modal');
    if (existingModal) existingModal.remove();

    const helpModal = document.createElement('div');
    helpModal.className = 'keyboard-help-modal';
    helpModal.innerHTML = `
        <div class="modal-backdrop" style="position: fixed; top: 0; left: 0; width: 100%; height: 100%; background: rgba(0,0,0,0.7); z-index: 10000; display: flex; align-items: center; justify-content: center; backdrop-filter: blur(4px);">
            <div class="modal-content" style="background: var(--color-surface); padding: 2rem; border-radius: var(--border-radius-xl); max-width: 500px; box-shadow: var(--shadow-lg); border: 1px solid var(--color-border);">
                <h3 style="margin-bottom: 1.5rem; color: var(--color-primary); display: flex; align-items: center; gap: 0.5rem;">
                    ⌨️ Atajos de Teclado
                </h3>
                <div style="display: grid; gap: 1rem;">
                    <div class="shortcut-group">
                        <h4 style="color: var(--color-secondary); margin-bottom: 0.5rem; font-size: 1rem;">Navegación</h4>
                        <div class="shortcut-item" style="display: flex; justify-content: space-between; padding: 0.5rem 0; border-bottom: 1px solid var(--color-border);">
                            <span>Buscar módulos</span>
                            <kbd style="background: var(--color-background); padding: 0.25rem 0.5rem; border-radius: var(--border-radius-sm); font-family: var(--font-family-mono); border: 1px solid var(--color-border);">Ctrl+F</kbd>
                        </div>
                        <div class="shortcut-item" style="display: flex; justify-content: space-between; padding: 0.5rem 0; border-bottom: 1px solid var(--color-border);">
                            <span>Toggle sidebar</span>
                            <kbd style="background: var(--color-background); padding: 0.25rem 0.5rem; border-radius: var(--border-radius-sm); font-family: var(--font-family-mono); border: 1px solid var(--color-border);">Ctrl+B</kbd>
                        </div>
                        <div class="shortcut-item" style="display: flex; justify-content: space-between; padding: 0.5rem 0; border-bottom: 1px solid var(--color-border);">
                            <span>Cambiar tab sidebar</span>
                            <kbd style="background: var(--color-background); padding: 0.25rem 0.5rem; border-radius: var(--border-radius-sm); font-family: var(--font-family-mono); border: 1px solid var(--color-border);">Ctrl+1/2/3</kbd>
                        </div>
                        <div class="shortcut-item" style="display: flex; justify-content: space-between; padding: 0.5rem 0; border-bottom: 1px solid var(--color-border);">
                            <span>Ver análisis del proyecto</span>
                            <kbd style="background: var(--color-background); padding: 0.25rem 0.5rem; border-radius: var(--border-radius-sm); font-family: var(--font-family-mono); border: 1px solid var(--color-border);">Alt+A</kbd>
                        </div>
                        <div class="shortcut-item" style="display: flex; justify-content: space-between; padding: 0.5rem 0; border-bottom: 1px solid var(--color-border);">
                            <span>Ver documentación métricas</span>
                            <kbd style="background: var(--color-background); padding: 0.25rem 0.5rem; border-radius: var(--border-radius-sm); font-family: var(--font-family-mono); border: 1px solid var(--color-border);">Ctrl+M</kbd>
                        </div>
                    </div>

                    <div class="shortcut-group">
                        <h4 style="color: var(--color-secondary); margin-bottom: 0.5rem; font-size: 1rem;">General</h4>
                        <div class="shortcut-item" style="display: flex; justify-content: space-between; padding: 0.5rem 0; border-bottom: 1px solid var(--color-border);">
                            <span>Mostrar esta ayuda</span>
                            <kbd style="background: var(--color-background); padding: 0.25rem 0.5rem; border-radius: var(--border-radius-sm); font-family: var(--font-family-mono); border: 1px solid var(--color-border);">?</kbd>
                        </div>
                        <div class="shortcut-item" style="display: flex; justify-content: space-between; padding: 0.5rem 0;">
                            <span>Cerrar modal/menú o limpiar búsqueda</span>
                            <kbd style="background: var(--color-background); padding: 0.25rem 0.5rem; border-radius: var(--border-radius-sm); font-family: var(--font-family-mono); border: 1px solid var(--color-border);">Esc</kbd>
                        </div>
                    </div>
                </div>
                <p style="margin-top: 1rem; font-size: 0.85rem; color: var(--color-text-secondary);">
                    Mientras escribes en un campo de texto solo está activo <kbd>Esc</kbd>.
                </p>
                <div style="margin-top: 1.5rem; text-align: center;">
                    <button onclick="this.closest('.keyboard-help-modal').remove()"
                            style="padding: 0.75rem 1.5rem; background: var(--color-secondary); color: white; border: none; border-radius: var(--border-radius-md); cursor: pointer; font-size: 0.9rem; transition: background-color var(--transition-fast);">
                        Cerrar
                    </button>
                </div>
            </div>
        </div>
    `;

    document.body.appendChild(helpModal);

    // Close on backdrop click
    helpModal.querySelector('.modal-backdrop').addEventListener('click', function(e) {
        if (e.target === this) {
            helpModal.remove();
        }
    });

    // Auto-focus close button
    const closeButton = helpModal.querySelector('button');
    setTimeout(() => closeButton.focus(), 100);
}

function showAnalysisHelp(analysisType, thresholdProfile = 'normal') {
    // Remove existing modal if any
    const existingModal = document.querySelector('.analysis-help-modal');
    if (existingModal) existingModal.remove();

    let content = '';
    let title = '';
    let icon = '';

    if (analysisType === 'basic') {
        icon = '🎯';

        if (thresholdProfile === 'permissive') {
            title = 'Análisis de Calidad - Detección Inclusiva';
            content = `
                <h4>¿Qué es este análisis?</h4>
                <p>Este análisis inclusivo está configurado para detectar la <strong>mayor cantidad de problemas posibles</strong>, incluyendo los más leves.</p>

                <h4>Configuración actual:</h4>
                <ul>
                    <li><strong>Threshold Profile:</strong> Permissive</li>
                    <li><strong>Thresholds LOW:</strong> Utiliza umbrales muy bajos para capturar incluso problemas menores</li>
                    <li><strong>Filosofía:</strong> "Es mejor detectar un falso positivo que perderse un problema real"</li>
                    <li><strong>Algoritmo simple:</strong> Cálculo directo basado en proporción de entidades problemáticas</li>
                </ul>

                <h4>¿Cuándo usar este perfil?</h4>
                <ul>
                    <li>Durante el aprendizaje y mejora de buenas prácticas</li>
                    <li>En proyectos donde se quiere ser muy estricto con la calidad</li>
                    <li>Para detectar todos los posibles puntos de mejora</li>
                    <li>En auditorías exhaustivas de código</li>
                </ul>

                <h4>Nota:</h4>
                <p>Este perfil puede generar más alertas de las necesarias en proyectos maduros, pero es excelente para elevar estándares de calidad.</p>
            `;
        } else { // normal
            title = 'Análisis de Calidad - Detección Balanceada';
            content = `
                <h4>¿Qué es este análisis?</h4>
                <p>Este análisis balanceado está diseñado para la <strong>detección equilibrada</strong> de problemas de calidad en tu código.</p>

                <h4>Configuración actual:</h4>
                <ul>
                    <li><strong>Threshold Profile:</strong> Normal</li>
                    <li><strong>Thresholds MEDIUM:</strong> Utiliza umbrales moderados para detectar problemas significativos</li>
                    <li><strong>Filosofía:</strong> Balance entre detección temprana y ruido</li>
                    <li><strong>Algoritmo simple:</strong> Cálculo directo basado en proporción de entidades problemáticas</li>
                </ul>

                <h4>¿Cuándo usar este perfil?</h4>
                <ul>
                    <li>Durante el desarrollo para monitoreo continuo</li>
                    <li>En proyectos en desarrollo activo</li>
                    <li>Como evaluación estándar de calidad</li>
                    <li>Para equipos que buscan un balance práctico</li>
                </ul>

                <h4>Complemento:</h4>
                <p>En este perfil también se muestra el <strong>Análisis Avanzado</strong> para comparar con criterios más estrictos.</p>
            `;
        }
    } else if (analysisType === 'advanced') {
        title = 'Análisis Avanzado - Detección Crítica';
        icon = '🔍';
        content = `
            <h4>¿Qué es este análisis?</h4>
            <p>Este análisis avanzado está diseñado para la <strong>detección crítica</strong> de problemas serios de calidad.</p>

            <h4>Características principales:</h4>
            <ul>
                <li><strong>Thresholds HIGH:</strong> Utiliza umbrales estrictos que solo detectan problemas realmente serios</li>
                <li><strong>Ponderación 3x:</strong> Las entidades de alta complejidad pesan 3 veces más en el cálculo</li>
                <li><strong>Algoritmo sofisticado:</strong> Evaluación más precisa de la calidad real del código</li>
                <li><strong>Más estricto:</strong> Solo reporta problemas que requieren atención inmediata</li>
            </ul>

            <h4>¿Cuándo usar este análisis?</h4>
            <ul>
                <li>Para evaluaciones finales antes de producción</li>
                <li>En proyectos maduros con altos estándares</li>
                <li>Para identificar hotspots críticos de refactoring</li>
                <li>En auditorías de calidad de código</li>
            </ul>

            <h4>Threshold Profiles:</h4>
            <ul>
                <li><strong>Normal:</strong> Se muestra junto al análisis básico para comparación</li>
                <li><strong>Strict:</strong> Es el único análisis mostrado (solo problemas críticos)</li>
            </ul>

            <h4>Nota importante:</h4>
            <p>Los scores pueden ser significativamente diferentes al análisis básico debido a los criterios más estrictos.</p>
        `;
    }

    const helpModal = document.createElement('div');
    helpModal.className = 'analysis-help-modal';
    helpModal.innerHTML = `
        <div class="analysis-help-content">
            <h3>${icon} ${title}</h3>
            ${content}
            <button class="analysis-help-close" onclick="this.closest('.analysis-help-modal').remove()">
                Cerrar
            </button>
        </div>
    `;

    document.body.appendChild(helpModal);

    // Close on backdrop click
    helpModal.addEventListener('click', function(e) {
        if (e.target === this) {
            helpModal.remove();
        }
    });

    // Auto-focus close button
    const closeButton = helpModal.querySelector('.analysis-help-close');
    setTimeout(() => closeButton.focus(), 100);
}

// Utility functions
function debounce(func, wait) {
    let timeout;
    return function executedFunction(...args) {
        const later = () => {
            clearTimeout(timeout);
            func(...args);
        };
        clearTimeout(timeout);
        timeout = setTimeout(later, wait);
    };
}

function escapeRegExp(string) {
    return string.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

function initializeTooltips() {
    // Crear un elemento tooltip personalizado
    const tooltip = document.createElement('div');
    tooltip.className = 'custom-tooltip';
    tooltip.style.cssText = `
        position: absolute;
        background: var(--color-primary);
        color: white;
        padding: 8px 12px;
        border-radius: 6px;
        font-size: 13px;
        z-index: 1000;
        max-width: 300px;
        word-wrap: break-word;
        line-height: 1.4;
        box-shadow: 0 4px 12px rgba(0, 0, 0, 0.15);
        pointer-events: none;
        opacity: 0;
        transition: opacity 0.2s ease;
        border: 1px solid rgba(255, 255, 255, 0.2);
    `;
    document.body.appendChild(tooltip);

    // Agregar eventos a todos los elementos con tooltip
    const tooltipElements = document.querySelectorAll('[title]');

    tooltipElements.forEach(element => {
        const originalTitle = element.getAttribute('title');

        // Remover el title original para evitar tooltip nativo
        element.removeAttribute('title');
        element.setAttribute('data-tooltip', originalTitle);

        element.addEventListener('mouseenter', function(e) {
            const tooltipText = e.target.getAttribute('data-tooltip');
            if (tooltipText) {
                tooltip.textContent = tooltipText;
                tooltip.style.opacity = '1';

                // Posicionar el tooltip
                const rect = e.target.getBoundingClientRect();
                const tooltipRect = tooltip.getBoundingClientRect();

                let left = rect.left + (rect.width / 2) - (tooltipRect.width / 2);
                let top = rect.top - tooltipRect.height - 8;

                // Ajustar si se sale de la pantalla
                if (left < 10) left = 10;
                if (left + tooltipRect.width > window.innerWidth - 10) {
                    left = window.innerWidth - tooltipRect.width - 10;
                }

                if (top < 10) {
                    top = rect.bottom + 8;
                }

                tooltip.style.left = left + window.scrollX + 'px';
                tooltip.style.top = top + window.scrollY + 'px';
            }
        });

        element.addEventListener('mouseleave', function() {
            tooltip.style.opacity = '0';
        });

        element.addEventListener('mousemove', function(e) {
            // Seguir el cursor para tooltips largos
            const tooltipText = e.target.getAttribute('data-tooltip');
            if (tooltipText && tooltipText.length > 100) {
                const rect = e.target.getBoundingClientRect();
                const tooltipRect = tooltip.getBoundingClientRect();

                let left = e.clientX - (tooltipRect.width / 2);
                let top = e.clientY - tooltipRect.height - 15;

                // Ajustar límites
                if (left < 10) left = 10;
                if (left + tooltipRect.width > window.innerWidth - 10) {
                    left = window.innerWidth - tooltipRect.width - 10;
                }

                if (top < 10) {
                    top = e.clientY + 20;
                }

                tooltip.style.left = left + window.scrollX + 'px';
                tooltip.style.top = top + window.scrollY + 'px';
            }
        });
    });
}
