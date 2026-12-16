import { describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ActionMenu } from "@/components/ui/action-menu";

describe("ActionMenu", () => {
  it("supports keyboard navigation, escape focus return and item selection", async () => {
    const onPin = vi.fn();
    render(
      <ActionMenu
        label="更多操作"
        trigger={<span>...</span>}
        items={[
          { label: "置顶", onSelect: onPin },
          { label: "删除", tone: "danger", onSelect: () => {} },
        ]}
      />,
    );

    const trigger = screen.getByRole("button", { name: "更多操作" });
    await userEvent.click(trigger);
    const menu = await screen.findByRole("menu");
    expect(menu).toBeInTheDocument();
    await waitFor(() =>
      expect(screen.getByRole("menuitem", { name: "置顶" })).toHaveFocus(),
    );

    await userEvent.keyboard("{ArrowDown}");
    expect(screen.getByRole("menuitem", { name: "删除" })).toHaveFocus();
    await userEvent.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("menu")).toBeNull());
    expect(trigger).toHaveFocus();

    await userEvent.click(trigger);
    await userEvent.click(await screen.findByRole("menuitem", { name: "置顶" }));
    expect(onPin).toHaveBeenCalledOnce();
  });
});
