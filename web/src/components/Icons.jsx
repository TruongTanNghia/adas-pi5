/** Mũi tên thao tác dẫn đường theo enum Maneuver của Routes API. */
const P = {
  straight: (
    <>
      <path d="M24 42V8" />
      <path d="M13 19 24 8l11 11" />
    </>
  ),
  right: (
    <>
      <path d="M16 42V24q0-8 8-8h14" />
      <path d="M30 8l8 8-8 8" />
    </>
  ),
  slight: (
    <>
      <path d="M18 42V28L34 12" />
      <path d="M22 12h12v12" />
    </>
  ),
  sharp: (
    <>
      <path d="M16 42V10l20 22" />
      <path d="M36 20v12H24" />
    </>
  ),
  uturn: (
    <>
      <path d="M32 42V18a8 8 0 0 0-16 0v14" />
      <path d="M8 24l8 8 8-8" />
    </>
  ),
  roundabout: (
    <>
      <circle cx="24" cy="26" r="8" />
      <path d="M24 42v-8M30 20l8-8" />
      <path d="M30 12h8v8" />
    </>
  ),
  merge: (
    <>
      <path d="M14 42q0-14 10-22V8M34 42q0-14-10-22" />
      <path d="M15 17 24 8l9 9" />
    </>
  ),
  fork: (
    <>
      <path d="M24 42V26L14 12M24 26l10-14" />
      <path d="M28 12h6v6" />
    </>
  ),
  dest: (
    <>
      <path d="M24 44s-12-12-12-22a12 12 0 0 1 24 0c0 10-12 22-12 22z" />
      <circle cx="24" cy="22" r="4" />
    </>
  ),
};

const MAP = {
  STRAIGHT: ["straight"], DEPART: ["straight"], NAME_CHANGE: ["straight"],
  TURN_RIGHT: ["right"], TURN_LEFT: ["right", true],
  TURN_SLIGHT_RIGHT: ["slight"], TURN_SLIGHT_LEFT: ["slight", true],
  TURN_SHARP_RIGHT: ["sharp"], TURN_SHARP_LEFT: ["sharp", true],
  UTURN_LEFT: ["uturn"], UTURN_RIGHT: ["uturn", true],
  RAMP_RIGHT: ["slight"], RAMP_LEFT: ["slight", true],
  FORK_RIGHT: ["fork"], FORK_LEFT: ["fork", true],
  ROUNDABOUT_RIGHT: ["roundabout"], ROUNDABOUT_LEFT: ["roundabout", true],
  MERGE: ["merge"], DESTINATION: ["dest"],
};

export function ManeuverIcon({ maneuver, size = 64 }) {
  const [key, mirror] = MAP[maneuver] || ["straight"];
  return (
    <svg viewBox="0 0 48 48" width={size} height={size} className="maneuver"
      fill="none" stroke="currentColor" strokeWidth="4.5" strokeLinecap="round" strokeLinejoin="round">
      <g transform={mirror ? "translate(48 0) scale(-1 1)" : undefined}>{P[key]}</g>
    </svg>
  );
}

/** Biển báo vẽ bằng SVG theo nhóm (cấm / nguy hiểm / hiệu lệnh / chỉ dẫn / tốc độ). */
export function SignIcon({ sign, size = 54 }) {
  const t = sign.type;
  const txt = sign.value ? String(sign.value) : (sign.code || "").replace(/^(GEN-)/, "").slice(0, 6);
  if (t === "speed_limit" || t === "prohibitory" || t === "end_limit") {
    const end = t === "end_limit";
    return (
      <svg viewBox="0 0 60 60" width={size} height={size}>
        <circle cx="30" cy="30" r="27" fill="#fff" stroke={end ? "#111" : "#d32f2f"} strokeWidth={end ? 2 : 7} />
        {end && <path d="M12 48 48 12" stroke="#111" strokeWidth="4" />}
        {t === "prohibitory" && sign.code === "P.102" ? (
          <rect x="12" y="25" width="36" height="10" fill="#d32f2f" />
        ) : (
          <text x="30" y="31" textAnchor="middle" dominantBaseline="central" fontWeight="800"
            fontSize={sign.value ? 22 : 11} fill="#111">{sign.value ? sign.value : txt}</text>
        )}
      </svg>
    );
  }
  if (t === "warning") {
    return (
      <svg viewBox="0 0 60 60" width={size} height={size}>
        <path d="M30 5 56 52H4z" fill="#fbc02d" stroke="#d32f2f" strokeWidth="5" strokeLinejoin="round" />
        <text x="30" y="38" textAnchor="middle" fontWeight="900" fontSize="22" fill="#111">!</text>
      </svg>
    );
  }
  if (t === "mandatory") {
    return (
      <svg viewBox="0 0 60 60" width={size} height={size}>
        {sign.code === "R.122" ? (
          <>
            <path d="M18 3h24l15 15v24L42 57H18L3 42V18z" fill="#d32f2f" stroke="#fff" strokeWidth="3" />
            <text x="30" y="31" textAnchor="middle" dominantBaseline="central" fontWeight="800" fontSize="15" fill="#fff">STOP</text>
          </>
        ) : (
          <>
            <circle cx="30" cy="30" r="27" fill="#1565c0" stroke="#fff" strokeWidth="2" />
            <text x="30" y="31" textAnchor="middle" dominantBaseline="central" fontWeight="800" fontSize="11" fill="#fff">{txt}</text>
          </>
        )}
      </svg>
    );
  }
  return (
    <svg viewBox="0 0 60 60" width={size} height={size}>
      <rect x="4" y="8" width="52" height="44" rx="5" fill="#1565c0" stroke="#fff" strokeWidth="2" />
      <text x="30" y="31" textAnchor="middle" dominantBaseline="central" fontWeight="800" fontSize="11" fill="#fff">{txt}</text>
    </svg>
  );
}
