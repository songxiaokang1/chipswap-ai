import type { SVGProps } from "react";

type IconProps = SVGProps<SVGSVGElement> & { size?: number };

export function CheckIcon({ size = 14, ...props }: IconProps) {
  return (
    <svg width={size} height={size} viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" {...props}>
      <path d="M3.2 8.4L6.5 11.6L12.8 4.8" />
    </svg>
  );
}

export function XIcon({ size = 14, ...props }: IconProps) {
  return (
    <svg width={size} height={size} viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" {...props}>
      <path d="M4.2 4.2L11.8 11.8M11.8 4.2L4.2 11.8" />
    </svg>
  );
}

export function DocumentIcon({ size = 15, ...props }: IconProps) {
  return (
    <svg width={size} height={size} viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" {...props}>
      <path d="M9.5 2H4.5A1.5 1.5 0 0 0 3 3.5v9A1.5 1.5 0 0 0 4.5 14h7a1.5 1.5 0 0 0 1.5-1.5V5.5L9.5 2Z" />
      <path d="M9.5 2v3.5H13M5.5 8.5h5M5.5 11h3.5" />
    </svg>
  );
}

export function UploadIcon({ size = 15, ...props }: IconProps) {
  return (
    <svg width={size} height={size} viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" {...props}>
      <path d="M8 10.5V3.2M5.2 5.8L8 3l2.8 2.8" />
      <path d="M2.8 11.2v1.3A1.5 1.5 0 0 0 4.3 14h7.4a1.5 1.5 0 0 0 1.5-1.5v-1.3" />
    </svg>
  );
}

export function DownloadIcon({ size = 14, ...props }: IconProps) {
  return (
    <svg width={size} height={size} viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" {...props}>
      <path d="M8 2.8v7.4M5.2 7.6L8 10.4l2.8-2.8" />
      <path d="M2.8 11.5v1A1.5 1.5 0 0 0 4.3 14h7.4a1.5 1.5 0 0 0 1.5-1.5v-1" />
    </svg>
  );
}

export function ExternalLinkIcon({ size = 13, ...props }: IconProps) {
  return (
    <svg width={size} height={size} viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" {...props}>
      <path d="M9.5 2.5h4v4M13.5 2.5L7.5 8.5" />
      <path d="M12 9.2v3.3a1 1 0 0 1-1 1H3.5a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1h3.3" />
    </svg>
  );
}

export function ArrowRightIcon({ size = 13, ...props }: IconProps) {
  return (
    <svg width={size} height={size} viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" {...props}>
      <path d="M3.5 8h9M9.2 4.8L12.5 8l-3.3 3.2" />
    </svg>
  );
}

export function ArrowLeftIcon({ size = 13, ...props }: IconProps) {
  return (
    <svg width={size} height={size} viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" {...props}>
      <path d="M12.5 8h-9M6.8 4.8L3.5 8l3.3 3.2" />
    </svg>
  );
}

export function ChevronDownIcon({ size = 13, ...props }: IconProps) {
  return (
    <svg width={size} height={size} viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" {...props}>
      <path d="M4.2 6.2L8 10l3.8-3.8" />
    </svg>
  );
}

export function RefreshIcon({ size = 13, ...props }: IconProps) {
  return (
    <svg width={size} height={size} viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" {...props}>
      <path d="M13 8a5 5 0 1 1-1.35-3.42" />
      <path d="M13 3.2v2.9h-2.9" />
    </svg>
  );
}

export function SparkleIcon({ size = 14, ...props }: IconProps) {
  return (
    <svg width={size} height={size} viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" {...props}>
      <path d="M8 2l1.3 4.1L13.5 7.5 9.3 8.8 8 13l-1.3-4.2L2.5 7.5l4.2-1.4L8 2Z" />
    </svg>
  );
}

export function ShieldCheckIcon({ size = 14, ...props }: IconProps) {
  return (
    <svg width={size} height={size} viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" {...props}>
      <path d="M8 1.8L13 3.8v3.9c0 3.1-2.1 5.6-5 6.5-2.9-.9-5-3.4-5-6.5V3.8L8 1.8Z" />
      <path d="M5.7 8.1l1.6 1.6 3.1-3.3" />
    </svg>
  );
}

export function AlertIcon({ size = 14, ...props }: IconProps) {
  return (
    <svg width={size} height={size} viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" {...props}>
      <path d="M8 2.4L14 13H2L8 2.4Z" />
      <path d="M8 6.4v3M8 11.2h.01" />
    </svg>
  );
}
