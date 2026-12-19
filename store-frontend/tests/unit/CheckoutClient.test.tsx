import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";

import { CheckoutClient } from "@/components/checkout/CheckoutClient";
import { M } from "@/constants/messages";

vi.mock("@/components/cart/CartLines", () => ({ CartLines: () => null }));
vi.mock("@/hooks/useCart", () => ({
  useCart: () => ({
    cart: { items: [{ is_campaign: false }, { is_campaign: true }], subtotal: 2200000, discount_total: 1100000, total: 1100000 },
  }),
}));
vi.mock("@/lib/api/shop", () => ({
  meApi: { addresses: async () => [{ id: 1, receiver_phone: "09120000000" }] },
  checkoutApi: {
    shippingMethods: async () => [{ id: 1, cost: 300000, title: "Shipping" }],
    paymentMethods: async () => [
      { code: "torobpay", title: "TorobPay", is_installment: true },
      { code: "sep", title: "SEP", is_installment: false },
    ],
  },
}));

it("keeps SEP selected and explains the disabled installment option below a mixed cart's payment list", async () => {
  render(<QueryClientProvider client={new QueryClient()}><CheckoutClient /></QueryClientProvider>);
  for (let step = 0; step < 3; step++) {
    fireEvent.click(await screen.findByRole("button", { name: M.checkout.next }));
  }
  const alert = await screen.findByRole("alert");
  const [sep, torob] = screen.getAllByRole("radio");
  expect(sep).toHaveAccessibleName("SEP");
  expect(sep).toBeEnabled();
  expect(sep).toBeChecked();
  expect(torob).toHaveAccessibleName(/TorobPay/);
  expect(torob).toBeDisabled();
  expect(torob).toHaveAccessibleDescription(M.checkout.campaignInstallmentBlocked);
  expect(alert.querySelector("svg")).toBeInTheDocument();
  expect(torob.compareDocumentPosition(alert) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
});
