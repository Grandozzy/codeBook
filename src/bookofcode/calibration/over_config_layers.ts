interface ValueTransformer<T> { transform(raw: string): T }
class IdentityTransformer implements ValueTransformer<string> { transform(raw: string): string { return raw; } }
interface ConfigProvider { get(key: string): string | undefined }
class EnvConfigProvider implements ConfigProvider { get(key: string): string | undefined { return process.env[key]; } }
class ConfigProviderFactory {
  create(kind: 'env'): ConfigProvider { return new EnvConfigProvider(); }
}
export function getApiBaseUrl(): string {
  const provider = new ConfigProviderFactory().create('env');
  const raw = provider.get('API_BASE_URL');
  return new IdentityTransformer().transform(raw ?? 'http://localhost:3000');
}
