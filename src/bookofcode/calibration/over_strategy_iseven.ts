interface ParityStrategy { check(n: number): boolean }
class ModuloParityStrategy implements ParityStrategy { check(n: number): boolean { return n % 2 === 0; } }
class ParityStrategyFactory {
  private static registry = new Map<string, ParityStrategy>();
  static register(name: string, strategy: ParityStrategy): void { ParityStrategyFactory.registry.set(name, strategy); }
  static get(name: string): ParityStrategy {
    const found = ParityStrategyFactory.registry.get(name);
    if (!found) throw new Error('No strategy ' + name);
    return found;
  }
}
ParityStrategyFactory.register('modulo', new ModuloParityStrategy());
export function isEven(n: number): boolean {
  return ParityStrategyFactory.get('modulo').check(n);
}
