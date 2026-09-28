import {
  BadRequestException,
  Injectable,
  Logger,
  NotFoundException,
} from '@nestjs/common';
import { PrismaService } from '../../prisma/prisma.service';
import { OutboxService } from '../../outbox/application/outbox.service';
import { Prisma } from '@prisma/client';

export interface SkuInventoryView {
  id: number;
  branch_id: number;
  sku_code: string;
  name: string;
  on_hand: number;
  par_level: number;
  unit: string;
  status: 'HEALTHY' | 'LOW' | 'CRITICAL';
  is_low_stock: boolean;
  recipe_links_count: number;
}

@Injectable()
export class InventoryService {
  private readonly logger = new Logger(InventoryService.name);

  constructor(
    private readonly prisma: PrismaService,
    private readonly outboxService: OutboxService,
  ) {}

  /**
   * Get all inventory items with computed stock health & par levels
   */
  async getInventory(branchId: number, lowStockOnly?: boolean) {
    const skus = await this.prisma.inventory_skus.findMany({
      where: { branch_id: branchId },
      include: {
        recipe_components: {
          include: {
            menu_items: true,
          },
        },
      },
      orderBy: { name: 'asc' },
    });

    const items: SkuInventoryView[] = skus.map((item) => {
      const onHand = Number(item.on_hand);
      const parLevel = Number(item.par_level);
      const isLowStock = onHand <= parLevel;
      const isCritical = onHand <= parLevel * 0.5;
      const status: 'HEALTHY' | 'LOW' | 'CRITICAL' = isCritical
        ? 'CRITICAL'
        : isLowStock
        ? 'LOW'
        : 'HEALTHY';

      return {
        id: item.id,
        branch_id: item.branch_id,
        sku_code: item.sku_code,
        name: item.name,
        on_hand: onHand,
        par_level: parLevel,
        unit: item.unit,
        status,
        is_low_stock: isLowStock,
        recipe_links_count: item.recipe_components.length,
      };
    });

    // Prioritize low stock / critical at the top
    items.sort((a, b) => {
      const severityScore = (s: SkuInventoryView) => (s.status === 'CRITICAL' ? 2 : s.status === 'LOW' ? 1 : 0);
      return severityScore(b) - severityScore(a) || a.name.localeCompare(b.name);
    });

    const filtered = lowStockOnly ? items.filter((i) => i.is_low_stock) : items;

    return {
      total_items: items.length,
      low_stock_count: items.filter((i) => i.is_low_stock).length,
      critical_count: items.filter((i) => i.status === 'CRITICAL').length,
      healthy_count: items.filter((i) => i.status === 'HEALTHY').length,
      items: filtered,
    };
  }

  /**
   * Get active low stock alerts for branch
   */
  async getLowStockAlerts(branchId: number) {
    const result = await this.getInventory(branchId, true);
    return {
      count: result.items.length,
      alerts: result.items,
    };
  }

  /**
   * Restock / add quantity to an inventory SKU
   */
  async restockSku(skuId: number, branchId: number, quantityToAdd: number) {
    if (quantityToAdd <= 0) {
      throw new BadRequestException('Restock quantity must be greater than zero');
    }

    const sku = await this.prisma.inventory_skus.findFirst({
      where: { id: skuId, branch_id: branchId },
    });

    if (!sku) {
      throw new NotFoundException(`Inventory SKU #${skuId} not found in branch #${branchId}`);
    }

    const currentOnHand = Number(sku.on_hand);
    const newOnHand = Number((currentOnHand + quantityToAdd).toFixed(3));

    const updated = await this.prisma.inventory_skus.update({
      where: { id: skuId },
      data: {
        on_hand: new Prisma.Decimal(newOnHand),
      },
    });

    this.logger.log(
      `Restocked SKU '${sku.sku_code}' by +${quantityToAdd} ${sku.unit}. Previous: ${currentOnHand}, New: ${newOnHand}`,
    );

    // Emit Realtime event
    await this.outboxService.emitInventoryUpdated({
      skuId: sku.id,
      skuCode: sku.sku_code,
      name: sku.name,
      onHand: newOnHand,
      parLevel: Number(sku.par_level),
      unit: sku.unit,
      branchId,
      changeAmount: quantityToAdd,
    });

    return {
      message: `Restocked ${sku.name} by +${quantityToAdd} ${sku.unit}`,
      item: {
        id: updated.id,
        sku_code: updated.sku_code,
        name: updated.name,
        on_hand: Number(updated.on_hand),
        par_level: Number(updated.par_level),
        unit: updated.unit,
        is_low_stock: Number(updated.on_hand) <= Number(updated.par_level),
      },
    };
  }

  /**
   * Manually set stock level for an inventory SKU
   */
  async setStockLevel(skuId: number, branchId: number, onHand: number) {
    if (onHand < 0) {
      throw new BadRequestException('Stock on hand cannot be negative');
    }

    const sku = await this.prisma.inventory_skus.findFirst({
      where: { id: skuId, branch_id: branchId },
    });

    if (!sku) {
      throw new NotFoundException(`Inventory SKU #${skuId} not found in branch #${branchId}`);
    }

    const previousOnHand = Number(sku.on_hand);
    const parLevel = Number(sku.par_level);

    const updated = await this.prisma.inventory_skus.update({
      where: { id: skuId },
      data: {
        on_hand: new Prisma.Decimal(onHand),
      },
    });

    const isLow = onHand <= parLevel;

    // Check if it triggered a low stock state
    if (isLow) {
      await this.outboxService.emitLowStockAlert({
        skuId: sku.id,
        skuCode: sku.sku_code,
        name: sku.name,
        onHand,
        parLevel,
        unit: sku.unit,
        branchId,
      });
    }

    await this.outboxService.emitInventoryUpdated({
      skuId: sku.id,
      skuCode: sku.sku_code,
      name: sku.name,
      onHand,
      parLevel,
      unit: sku.unit,
      branchId,
      changeAmount: Number((onHand - previousOnHand).toFixed(3)),
    });

    return {
      item: {
        id: updated.id,
        sku_code: updated.sku_code,
        name: updated.name,
        on_hand: Number(updated.on_hand),
        par_level: Number(updated.par_level),
        unit: updated.unit,
        is_low_stock: isLow,
      },
    };
  }

  /**
   * Deduct inventory based on recipes when an order is accepted
   */
  async deductForOrder(orderId: number, branchId: number) {
    const order = await this.prisma.orders.findUnique({
      where: { id: orderId },
      include: {
        order_items: {
          include: {
            menu_items: {
              include: {
                recipe_components: {
                  include: {
                    inventory_skus: true,
                  },
                },
              },
            },
          },
        },
      },
    });

    if (!order) return;

    // Aggregate required deduction quantities by SKU ID
    const skuDeductions = new Map<number, { sku: any; totalQty: number }>();

    for (const item of order.order_items) {
      const recipes = item.menu_items?.recipe_components || [];
      for (const recipe of recipes) {
        const sku = recipe.inventory_skus;
        if (!sku || sku.branch_id !== branchId) continue;

        const needed = Number(recipe.quantity) * item.quantity;
        const current = skuDeductions.get(sku.id) || { sku, totalQty: 0 };
        current.totalQty += needed;
        skuDeductions.set(sku.id, current);
      }
    }

    if (skuDeductions.size === 0) return;

    // Apply deductions & check for low stock thresholds
    for (const [skuId, entry] of skuDeductions.entries()) {
      const currentOnHand = Number(entry.sku.on_hand);
      const newOnHand = Math.max(0, Number((currentOnHand - entry.totalQty).toFixed(3)));
      const parLevel = Number(entry.sku.par_level);

      await this.prisma.inventory_skus.update({
        where: { id: skuId },
        data: {
          on_hand: new Prisma.Decimal(newOnHand),
        },
      });

      this.logger.log(
        `Order #${orderId} deducted ${entry.totalQty} ${entry.sku.unit} of '${entry.sku.name}'. Remaining: ${newOnHand} (Par: ${parLevel})`,
      );

      // Trigger realtime low stock alert if on_hand is now <= par_level
      if (newOnHand <= parLevel) {
        this.logger.warn(`⚠️ LOW STOCK ALERT: '${entry.sku.name}' is at ${newOnHand} ${entry.sku.unit} <= par ${parLevel}`);
        await this.outboxService.emitLowStockAlert({
          skuId: entry.sku.id,
          skuCode: entry.sku.sku_code,
          name: entry.sku.name,
          onHand: newOnHand,
          parLevel,
          unit: entry.sku.unit,
          branchId,
        });
      }

      await this.outboxService.emitInventoryUpdated({
        skuId: entry.sku.id,
        skuCode: entry.sku.sku_code,
        name: entry.sku.name,
        onHand: newOnHand,
        parLevel,
        unit: entry.sku.unit,
        branchId,
        changeAmount: -entry.totalQty,
      });
    }
  }
}
