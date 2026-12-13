export interface SalaryEstimate {
  gross: number;
  inss: number;
  irrf: number;
  net: number;
}

const INSS_BRACKETS = [
  { ceiling: 162100, rate: 0.075 },
  { ceiling: 290284, rate: 0.09 },
  { ceiling: 435427, rate: 0.12 },
  { ceiling: 847555, rate: 0.14 },
] as const;

const IRRF_BRACKETS = [
  { ceiling: 242880, rate: 0, deduction: 0 },
  { ceiling: 282665, rate: 0.075, deduction: 18216 },
  { ceiling: 375105, rate: 0.15, deduction: 39416 },
  { ceiling: 466468, rate: 0.225, deduction: 67549 },
  { ceiling: Infinity, rate: 0.275, deduction: 90873 },
] as const;

export function estimateBrazilCltSalary(gross: number): SalaryEstimate {
  const grossCents = Math.max(0, Math.round(gross));
  let previousCeiling = 0;
  let inss = 0;
  for (const bracket of INSS_BRACKETS) {
    const taxable = Math.max(0, Math.min(grossCents, bracket.ceiling) - previousCeiling);
    inss += Math.round(taxable * bracket.rate);
    previousCeiling = bracket.ceiling;
  }

  const irrfBase = Math.max(0, grossCents - inss);
  const irrfBracket = IRRF_BRACKETS.find(bracket => irrfBase <= bracket.ceiling) ?? IRRF_BRACKETS.at(-1)!;
  const beforeRelief = Math.max(0, Math.round(irrfBase * irrfBracket.rate) - irrfBracket.deduction);
  const relief = grossCents <= 500000 ? beforeRelief
    : grossCents <= 735000 ? Math.max(0, Math.round(97862 - 0.133145 * grossCents))
      : 0;
  const irrf = Math.max(0, beforeRelief - relief);
  return { gross: grossCents, inss, irrf, net: Math.max(0, grossCents - inss - irrf) };
}

export function distributeNetSalary(net: number, firstGross: number, secondGross: number) {
  const totalGross = firstGross + secondGross;
  if (!totalGross) return [0, 0] as const;
  const first = Math.round(net * firstGross / totalGross);
  return [first, net - first] as const;
}
