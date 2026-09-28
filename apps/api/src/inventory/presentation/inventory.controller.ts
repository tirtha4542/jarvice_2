import {
  Body,
  Controller,
  Get,
  Param,
  ParseIntPipe,
  Post,
  Put,
  Query,
} from '@nestjs/common';
import { InventoryService } from '../application/inventory.service';
import { RestockDto, SetStockDto } from '../application/dto/update-stock.dto';
import { Actor } from '../../auth/infrastructure/decorators/actor.decorator';
import { RequirePermissions } from '../../auth/infrastructure/decorators/permissions.decorator';
import { ActorContext } from '../../auth/domain/actor-context.interface';

@Controller('inventory')
export class InventoryController {
  constructor(private readonly inventoryService: InventoryService) {}

  /**
   * GET /inventory
   * Retrieve branch inventory and computed stock health
   */
  @Get()
  @RequirePermissions('inventory.read')
  async getInventory(
    @Query('low_stock_only') lowStockOnly: string | undefined,
    @Actor() actor: ActorContext,
  ) {
    const branchId = Number(actor.branch_id);
    const isLowOnly = lowStockOnly === 'true' || lowStockOnly === '1';
    return this.inventoryService.getInventory(branchId, isLowOnly);
  }

  /**
   * GET /inventory/alerts
   * Retrieve active low stock alerts
   */
  @Get('alerts')
  @RequirePermissions('inventory.read')
  async getAlerts(@Actor() actor: ActorContext) {
    const branchId = Number(actor.branch_id);
    return this.inventoryService.getLowStockAlerts(branchId);
  }

  /**
   * POST /inventory/:id/restock
   * Add stock quantity to a specific SKU
   */
  @Post(':id/restock')
  @RequirePermissions('inventory.write')
  async restockSku(
    @Param('id', ParseIntPipe) id: number,
    @Body() dto: RestockDto,
    @Actor() actor: ActorContext,
  ) {
    const branchId = Number(actor.branch_id);
    return this.inventoryService.restockSku(id, branchId, dto.quantity);
  }

  /**
   * PUT /inventory/:id/stock
   * Directly set on_hand stock level
   */
  @Put(':id/stock')
  @RequirePermissions('inventory.write')
  async setStockLevel(
    @Param('id', ParseIntPipe) id: number,
    @Body() dto: SetStockDto,
    @Actor() actor: ActorContext,
  ) {
    const branchId = Number(actor.branch_id);
    return this.inventoryService.setStockLevel(id, branchId, dto.on_hand);
  }
}
