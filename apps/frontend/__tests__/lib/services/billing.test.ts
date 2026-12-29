import { BillingService } from '@/lib/services/billing';

jest.mock('@/lib/auth-helpers', () => ({ getAuthToken: jest.fn().mockResolvedValue('tok') }));

const lastBody = () => JSON.parse((global.fetch as jest.Mock).mock.calls[0][1].body);

describe('BillingService.startCheckout', () => {
  beforeEach(() => {
    (global.fetch as jest.Mock) = jest
      .fn()
      .mockResolvedValue({ ok: true, json: async () => ({ url: 'https://checkout.example/s' }) });
  });

  it('POSTs the checkout endpoint with the tier, monthly by default, and both return URLs', async () => {
    await expect(BillingService.startCheckout('team')).resolves.toEqual({ url: 'https://checkout.example/s' });
    const [url, init] = (global.fetch as jest.Mock).mock.calls[0];
    expect(url).toMatch(/\/api\/v1\/billing\/checkout$/);
    expect(init.method).toBe('POST');
    expect(init.headers.Authorization).toBe('Bearer tok');
    expect(lastBody()).toEqual({
      tier: 'team',
      interval: 'month',
      success_url: `${window.location.origin}/settings/billing?checkout=success`,
      cancel_url: `${window.location.origin}/settings/billing?checkout=cancelled`,
    });
  });

  it('sends the yearly interval when asked', async () => {
    await BillingService.startCheckout('pro', 'year');
    expect(lastBody()).toMatchObject({ tier: 'pro', interval: 'year' });
  });

  it('carries the status of a refusal (403 Academic, 422 bad interval, 503 missing price)', async () => {
    (global.fetch as jest.Mock) = jest.fn().mockResolvedValue({ ok: false, status: 403, json: async () => ({}) });
    await expect(BillingService.startCheckout('academic')).rejects.toThrow('HTTP 403');
  });
});
