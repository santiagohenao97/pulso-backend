variable "region" {
  description = "Región de AWS. Lejos de producción (us-east-1)."
  type        = string
  default     = "us-east-2"
}

variable "tipo_instancia" {
  description = "Tamaño de la máquina."
  type        = string
  default     = "t3.micro"
}

variable "imagen" {
  description = "Imagen pública del backend en GHCR."
  type        = string
  default     = "ghcr.io/santiagohenao97/pulso-backend:v1.0.0"
}

variable "limite_por_minuto" {
  description = "Votos por IP por minuto. Alto: todo el salón sale a internet por la misma IP de la universidad."
  type        = number
  default     = 2000
}
