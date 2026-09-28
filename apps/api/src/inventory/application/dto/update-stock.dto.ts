import { IsNotEmpty, IsNumber, IsPositive, Min } from 'class-validator';

export class RestockDto {
  @IsNotEmpty()
  @IsNumber()
  @IsPositive()
  quantity: number;
}

export class SetStockDto {
  @IsNotEmpty()
  @IsNumber()
  @Min(0)
  on_hand: number;
}
