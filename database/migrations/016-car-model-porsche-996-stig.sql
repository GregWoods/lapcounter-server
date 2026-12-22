-- The white Porsche in the built-in pictures: Scalextric's "The Stig" 996.
INSERT INTO car_models (car_category_id, manufacturer_id, name)
SELECT 1, 1, 'Scalextric Porsche 996 White "The Stig" (Porsche)'
WHERE NOT EXISTS (
    SELECT 1 FROM car_models WHERE name = 'Scalextric Porsche 996 White "The Stig" (Porsche)'
);
