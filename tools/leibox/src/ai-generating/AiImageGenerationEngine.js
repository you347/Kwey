// Native DOM port of the preserved reference HTML. No iframe or runtime eval.
import { createSurface } from "./motion-runtime";
export function mountAiImageGeneration(target, options = {}) {
const scope = createSurface(target, {"markup":"\n    <div class=\"container\">\n        <div class=\"title\">AI is designing the poster</div>\n        <div class=\"card\" id=\"interactive-card\">\n            <div class=\"grid\" id=\"dot-grid\"></div>\n        </div>\n    </div>\n\n    \n","css":"\n        :root {\n            --bg-primary: #ffffff;\n            --text-secondary: #a1a1aa;\n            --surface-01: #f4f4f5;\n            \n            --dot-base: #e4e4e7; \n            --dot-active-rgb: 152, 152, 152; \n            --dot-base-rgb: 228, 228, 231;\n        }\n\n        body {\n            margin: 0;\n            padding: 0;\n            min-height: 100vh;\n            display: flex;\n            align-items: center;\n            justify-content: center;\n            background-color: var(--bg-primary);\n            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif;\n            -webkit-font-smoothing: antialiased;\n            -moz-osx-font-smoothing: grayscale;\n        }\n\n        .container {\n            display: flex;\n            flex-direction: column;\n            gap: 20px;\n        }\n\n        .title {\n            color: var(--text-secondary);\n            font-size: 15px;\n            font-weight: 400;\n            padding-left: 4px;\n            letter-spacing: 0.3px;\n            display: flex;\n            align-items: center;\n            gap: 8px;\n        }\n\n        .title::after {\n            content: '';\n            display: inline-block;\n            width: 4px;\n            height: 4px;\n            background-color: var(--text-secondary);\n            border-radius: 50%;\n            animation: pulse 1.5s infinite opacity;\n        }\n\n        @keyframes pulse {\n            0%, 100% { opacity: 0.3; }\n            50% { opacity: 1; }\n        }\n\n        .card {\n            width: 420px;\n            height: 420px;\n            background-color: var(--surface-01);\n            border-radius: 24px;\n            position: relative;\n            display: flex;\n            align-items: center;\n            justify-content: center;\n            overflow: hidden;\n            box-shadow: 0 4px 6px -1px rgba(0, 0, 0, 0.01), 0 2px 4px -1px rgba(0, 0, 0, 0.01);\n        }\n\n        .grid {\n            display: grid;\n            grid-template-columns: repeat(20, 18px);\n            grid-template-rows: repeat(20, 18px);\n            place-items: center; \n        }\n\n        .dot {\n            width: 12px;\n            height: 12px;\n            background-color: var(--dot-base);\n            border-radius: 50%;\n            will-change: transform, background-color;\n            backface-visibility: hidden;\n            transform: translateZ(0) scale(0.333);\n        }\n    ","width":520,"height":560,"responsive":false}, options);
const { document, window, requestAnimationFrame, cancelAnimationFrame, setTimeout, clearTimeout, setInterval, clearInterval, ResizeObserver, IntersectionObserver, matchMedia } = scope;

        document.addEventListener('DOMContentLoaded', () => {
            const grid = document.getElementById('dot-grid');
            
            const cols = 20;
            const rows = 20;
            const dots = [];
            
            const effectRadius = 110; 
            
            const minScale = 0.333; 
            // 【核心调整】：把最大缩放值从 1 降到了 0.65，让点变得更小、更克制
            const maxScale = 0.65;     

            const baseRGB = [228, 228, 231];
            const activeRGB = [152, 152, 152]; 

            for (let i = 0; i < rows * cols; i++) {
                const dot = document.createElement('div');
                dot.className = 'dot';
                grid.appendChild(dot);
                
                dots.push({
                    el: dot,
                    x: (i % cols - cols / 2) * 18,     
                    y: (Math.floor(i / cols) - rows / 2) * 18
                });
            }

            const orbs = [
                { rx: 90, ry: 70, sx: 0.7, sy: 1.1, px: 0, py: 0, pulseSpeed: 0 },
                { rx: 70, ry: 95, sx: -1.2, sy: 0.8, px: 2, py: 1.5, pulseSpeed: 0.35 }
            ];

            const animateDots = (timestamp) => {
                const time = timestamp * 0.0012;

                const activeFocus = orbs.map(orb => {
                    const weight = orb.pulseSpeed > 0 
                        ? (Math.sin(time * orb.pulseSpeed) + 1) / 2 
                        : 1;

                    return {
                        x: Math.sin(time * orb.sx + orb.px) * orb.rx,
                        y: Math.cos(time * orb.sy + orb.py) * orb.ry,
                        weight: weight
                    };
                });

                dots.forEach((dot) => {
                    let combinedIntensity = 0;

                    activeFocus.forEach(focus => {
                        const dx = focus.x - dot.x;
                        const dy = focus.y - dot.y;
                        const distance = Math.sqrt(dx * dx + dy * dy);

                        if (distance < effectRadius) {
                            let intensity = 1 - (distance / effectRadius);
                            intensity = Math.pow(intensity, 1.4) * focus.weight; 
                            
                            combinedIntensity += intensity;
                        }
                    });

                    combinedIntensity = Math.min(1.0, combinedIntensity);

                    if (combinedIntensity > 0.01) {
                        const scale = minScale + (maxScale - minScale) * combinedIntensity;

                        const r = Math.round(baseRGB[0] + (activeRGB[0] - baseRGB[0]) * combinedIntensity);
                        const g = Math.round(baseRGB[1] + (activeRGB[1] - baseRGB[1]) * combinedIntensity);
                        const b = Math.round(baseRGB[2] + (activeRGB[2] - baseRGB[2]) * combinedIntensity);

                        dot.el.style.transform = `translateZ(0) scale(${scale})`;
                        dot.el.style.backgroundColor = `rgb(${r}, ${g}, ${b})`;
                    } else {
                        dot.el.style.transform = `translateZ(0) scale(${minScale})`;
                        dot.el.style.backgroundColor = 'var(--dot-base)';
                    }
                });

                requestAnimationFrame(animateDots);
            };

            requestAnimationFrame(animateDots);
        });
    

scope.ready();
return scope.controller;
}
