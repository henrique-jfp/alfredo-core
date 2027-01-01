import React, { useEffect } from 'react';
import { motion, AnimatePresence } from 'motion/react';
import { Home, Mic, Cpu, MessageSquare, Play, AlertTriangle } from 'lucide-react';
import { cn } from '../lib/utils';
import type { AlfredoState } from './AlfredoOrb';

interface AlfredoHologramProps {
  state: AlfredoState;
  audioLevel?: number;
  size?: 'sm' | 'md' | 'lg';
  variant?: 'full' | 'bust' | 'responsive';
  showBadge?: boolean;
  className?: string;
}

const STATE_META: Record<
  AlfredoState,
  {
    label: string;
    src: string;
    accent: string;
    rgb: string;
    badgeCls: string;
    icon: React.ComponentType<{ className?: string }>;
  }
> = {
  idle: {
    label: 'Ocioso',
    src: '/alfredo-avatar/idle.webp',
    accent: 'text-sky-300',
    rgb: '56, 189, 248',
    badgeCls: 'border-sky-400/30 bg-sky-500/12 text-sky-300',
    icon: Home,
  },
  listening: {
    label: 'Ouvindo',
    src: '/alfredo-avatar/listening.webp',
    accent: 'text-emerald-300',
    rgb: '52, 211, 153',
    badgeCls: 'border-emerald-400/35 bg-emerald-500/15 text-emerald-300',
    icon: Mic,
  },
  thinking: {
    label: 'Processando',
    src: '/alfredo-avatar/thinking.webp',
    accent: 'text-violet-300',
    rgb: '167, 139, 250',
    badgeCls: 'border-violet-400/35 bg-violet-500/15 text-violet-300',
    icon: Cpu,
  },
  speaking: {
    label: 'Falando',
    src: '/alfredo-avatar/speaking.webp',
    accent: 'text-cyan-300',
    rgb: '34, 211, 238',
    badgeCls: 'border-cyan-400/35 bg-cyan-500/15 text-cyan-300',
    icon: MessageSquare,
  },
  executing: {
    label: 'Executando',
    src: '/alfredo-avatar/executing.webp',
    accent: 'text-amber-300',
    rgb: '251, 191, 36',
    badgeCls: 'border-amber-400/35 bg-amber-500/15 text-amber-300',
    icon: Play,
  },
  error: {
    label: 'Erro',
    src: '/alfredo-avatar/error.webp',
    accent: 'text-rose-300',
    rgb: '251, 113, 133',
    badgeCls: 'border-rose-400/40 bg-rose-500/15 text-rose-300',
    icon: AlertTriangle,
  },
};

const SIZE_CLASSES = {
  sm: 'h-32 w-24',
  md: 'h-[204px] w-full md:h-44 md:w-36',
  lg: 'h-56 w-44',
};

export function AlfredoStateBadge({ state, className }: { state: AlfredoState; className?: string }) {
  const meta = STATE_META[state];
  const Icon = meta.icon;
  return (
    <div
      className={cn(
        'inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[10px] font-semibold uppercase tracking-[0.14em] transition-colors duration-300 w-fit',
        meta.badgeCls,
        className
      )}
    >
      <Icon className="h-3 w-3 shrink-0" />
      <span>{meta.label}</span>
    </div>
  );
}

export const AlfredoHologram = React.memo(function AlfredoHologram({
  state,
  audioLevel = 0,
  size = 'md',
  variant = 'full',
  showBadge = true,
  className,
}: AlfredoHologramProps) {
  const meta = STATE_META[state];
  const Icon = meta.icon;

  // Pré-carrega as demais poses em segundo plano após montar para troca instantânea
  useEffect(() => {
    const timer = setTimeout(() => {
      Object.values(STATE_META).forEach((m) => {
        if (m.src !== STATE_META.idle.src) {
          const img = new Image();
          img.src = m.src;
        }
      });
    }, 1200);
    return () => clearTimeout(timer);
  }, []);

  const voiceBoost = state === 'listening' || state === 'speaking' ? Math.min(1, Math.max(0, audioLevel)) : 0;
  const glowOpacity = 0.22 + voiceBoost * 0.28;
  const isResponsiveBust = variant === 'responsive';
  const isBustOnly = variant === 'bust';

  return (
    <div
      className={cn(
        'relative flex items-center select-none',
        isResponsiveBust
          ? 'flex-row gap-3.5 md:flex-col md:gap-0'
          : isBustOnly
          ? 'flex-row gap-3'
          : 'flex-col',
        className
      )}
    >
      {showBadge && (
        <AlfredoStateBadge
          state={state}
          className={
            isResponsiveBust ? 'order-2 md:order-1 md:mb-1.5' : isBustOnly ? 'order-2' : 'mb-1.5'
          }
        />
      )}

      <div
        className={cn(
          'relative flex items-end justify-center overflow-hidden',
          isResponsiveBust
            ? 'order-1 md:order-2 h-24 w-24 md:h-44 md:w-36'
            : isBustOnly
            ? 'order-1 h-24 w-24'
            : SIZE_CLASSES[size]
        )}
      >
        {/* Aura holográfica de fundo */}
        <div
          className="pointer-events-none absolute inset-0 transition-all duration-500"
          style={{
            background: `radial-gradient(ellipse at 50% 65%, rgba(${meta.rgb}, ${glowOpacity}) 0%, rgba(${meta.rgb}, 0.05) 48%, transparent 75%)`,
          }}
        />

        {/* Plataforma giratória SVG na base dos pés (apenas corpo inteiro) */}
        {!isBustOnly && (
        <svg
          viewBox="0 0 120 34"
          className={cn(
            'pointer-events-none absolute bottom-0 left-1/2 -translate-x-1/2 w-[92%] h-7 opacity-85',
            isResponsiveBust && 'hidden md:block'
          )}
          aria-hidden="true"
        >
          <ellipse
            cx="60"
            cy="18"
            rx="50"
            ry="10"
            fill="none"
            stroke={`rgba(${meta.rgb}, 0.45)`}
            strokeWidth="1.2"
            strokeDasharray="18 8 6 8"
          >
            <animateTransform
              attributeName="transform"
              type="rotate"
              from="0 60 18"
              to="360 60 18"
              dur={state === 'executing' ? '4s' : state === 'thinking' ? '7s' : '14s'}
              repeatCount="indefinite"
            />
          </ellipse>
          <ellipse
            cx="60"
            cy="18"
            rx="34"
            ry="6.5"
            fill="none"
            stroke={`rgba(${meta.rgb}, 0.65)`}
            strokeWidth="1"
            strokeDasharray="12 10"
          >
            <animateTransform
              attributeName="transform"
              type="rotate"
              from="360 60 18"
              to="0 60 18"
              dur="10s"
              repeatCount="indefinite"
            />
          </ellipse>
        </svg>
        )}

        {/* Ondas sonoras SVG ao redor da cabeça (Ouvindo / Falando) */}
        {(state === 'listening' || state === 'speaking') && (
          <svg
            viewBox="0 0 120 90"
            className="pointer-events-none absolute top-2 left-0 w-full h-1/2 opacity-80"
            aria-hidden="true"
          >
            <path d="M 24 38 A 18 18 0 0 1 24 58" fill="none" stroke={`rgba(${meta.rgb}, 0.7)`} strokeWidth="1.5" strokeLinecap="round">
              <animate attributeName="opacity" values="0.2;0.9;0.2" dur="1.2s" repeatCount="indefinite" />
            </path>
            <path d="M 16 32 A 25 25 0 0 1 16 64" fill="none" stroke={`rgba(${meta.rgb}, 0.45)`} strokeWidth="1.3" strokeLinecap="round">
              <animate attributeName="opacity" values="0.1;0.75;0.1" dur="1.2s" begin="0.3s" repeatCount="indefinite" />
            </path>
            <path d="M 96 38 A 18 18 0 0 0 96 58" fill="none" stroke={`rgba(${meta.rgb}, 0.7)`} strokeWidth="1.5" strokeLinecap="round">
              <animate attributeName="opacity" values="0.2;0.9;0.2" dur="1.2s" repeatCount="indefinite" />
            </path>
            <path d="M 104 32 A 25 25 0 0 0 104 64" fill="none" stroke={`rgba(${meta.rgb}, 0.45)`} strokeWidth="1.3" strokeLinecap="round">
              <animate attributeName="opacity" values="0.1;0.75;0.1" dur="1.2s" begin="0.3s" repeatCount="indefinite" />
            </path>
          </svg>
        )}

        {/* Anel energético na cintura (Processando / Executando) */}
        {(state === 'thinking' || state === 'executing') && (
          <svg
            viewBox="0 0 120 44"
            className="pointer-events-none absolute top-[44%] left-0 w-full h-11 z-20"
            aria-hidden="true"
          >
            <ellipse
              cx="60"
              cy="22"
              rx="48"
              ry="11"
              fill="none"
              stroke={`rgba(${meta.rgb}, 0.75)`}
              strokeWidth="1.6"
              strokeDasharray="24 14 8 14"
              transform="rotate(-8 60 22)"
            >
              <animateTransform
                attributeName="transform"
                type="rotate"
                from="-8 60 22"
                to="352 60 22"
                dur={state === 'executing' ? '2.4s' : '4.5s'}
                repeatCount="indefinite"
              />
            </ellipse>
          </svg>
        )}

        {/* Personagem holográfico com desintegração e materialização por varredura */}
        <AnimatePresence mode="wait">
          <motion.div
            key={state}
            initial={{
              opacity: 0,
              clipPath: 'inset(100% 0% 0% 0%)',
              filter: `brightness(2.1) blur(3px) drop-shadow(0 0 16px rgba(${meta.rgb}, 0.7))`,
            }}
            animate={{
              opacity: 1,
              clipPath: 'inset(0% 0% 0% 0%)',
              scale: 1 + voiceBoost * 0.03,
              filter: `brightness(${1 + voiceBoost * 0.22}) blur(0px) drop-shadow(0 0 12px rgba(${meta.rgb}, 0.35))`,
            }}
            exit={{
              opacity: 0,
              clipPath: 'inset(0% 0% 100% 0%)',
              filter: `brightness(1.9) blur(4px) drop-shadow(0 0 18px rgba(${meta.rgb}, 0.8))`,
            }}
            transition={{ duration: 0.34, ease: [0.22, 1, 0.36, 1] }}
            className="pointer-events-none relative z-10 h-full w-full"
          >
            <img
              src={meta.src}
              alt={`Alfredo — ${meta.label}`}
              className={cn(
                'h-full w-full mix-blend-screen',
                isResponsiveBust
                  ? 'object-cover object-[50%_12%] scale-[1.35] md:object-contain md:object-center md:scale-100'
                  : isBustOnly
                  ? 'object-cover object-[50%_12%] scale-[1.35]'
                  : 'object-contain',
                state === 'error' ? 'holo-glitch' : 'holo-breathe'
              )}
            />
          </motion.div>
        </AnimatePresence>

        {/* Feixe luminoso de materialização a cada troca de estado */}
        <motion.div
          key={`beam-${state}`}
          initial={{ top: '100%', opacity: 0.9 }}
          animate={{ top: '-10%', opacity: 0 }}
          transition={{ duration: 0.45, ease: 'easeOut' }}
          className="pointer-events-none absolute left-0 right-0 z-30 h-1.5"
          style={{
            background: `linear-gradient(90deg, transparent 0%, rgba(${meta.rgb}, 0.95) 50%, transparent 100%)`,
            boxShadow: `0 0 14px rgba(${meta.rgb}, 0.9)`,
          }}
        />

        {/* Scanlines holográficas sutis passando pela projeção */}
        <div
          className="pointer-events-none absolute inset-0 z-20 opacity-30 holo-scan"
          style={{
            background: `linear-gradient(180deg, transparent 0%, rgba(${meta.rgb}, 0.22) 50%, transparent 100%)`,
          }}
        />
      </div>
    </div>
  );
});
